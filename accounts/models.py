import re
import uuid

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .phones import PHONE_PATTERN, normalize_phone


class UserManager(BaseUserManager):
    use_in_migrations = True

    def get_by_natural_key(self, username):
        try:
            phone = normalize_phone(username)
        except ValidationError as exc:
            raise self.model.DoesNotExist from exc
        return self.get(phone=phone)

    def create_user(self, phone, password=None, **extra_fields):
        user = self.model(phone=normalize_phone(phone), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, phone, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("role", self.model.Role.ADMIN)
        if (
            not all(extra_fields[flag] is True for flag in ("is_staff", "is_superuser", "is_active"))
            or extra_fields["role"] != self.model.Role.ADMIN
        ):
            raise ValueError("A superuser must be an active administrator with staff access")
        return self.create_user(phone, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    class Role(models.TextChoices):
        STUDENT = "student", "Ученик"
        TEACHER = "teacher", "Преподаватель"
        ADMIN = "admin", "Администратор"

    phone = models.CharField("номер телефона", max_length=16, unique=True)
    role = models.CharField(max_length=10, choices=Role, default=Role.STUDENT)
    phone_verified_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    is_demo = models.BooleanField(default=False, editable=False)
    date_joined = models.DateTimeField(default=timezone.now, editable=False)

    USERNAME_FIELD = "phone"

    objects = UserManager()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(phone__regex=PHONE_PATTERN), name="user_phone_format"),
            models.CheckConstraint(
                condition=Q(role__in=["student", "teacher", "admin"]), name="user_role_valid"
            ),
        ]

    def clean(self):
        super().clean()
        self.phone = normalize_phone(self.phone)

    def save(self, *args, **kwargs):
        self.phone = normalize_phone(self.phone)
        super().save(*args, **kwargs)


class Profile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    patronymic = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return f"{self.last_name} {self.first_name}"


class PhoneChallenge(models.Model):
    class Purpose(models.TextChoices):
        REGISTER = "register", "Регистрация"
        RESET_PASSWORD = "reset_password", "Восстановление доступа"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    phone = models.CharField(max_length=16)
    purpose = models.CharField(max_length=20, choices=Purpose)
    code_digest = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["phone", "purpose", "-created_at"], name="challenge_lookup_idx")]
        constraints = [
            models.CheckConstraint(condition=Q(phone__regex=PHONE_PATTERN), name="challenge_phone_format"),
            models.CheckConstraint(condition=Q(expires_at__gt=F("created_at")), name="challenge_expiry_valid"),
            models.CheckConstraint(
                condition=Q(purpose__in=["register", "reset_password"]), name="challenge_purpose_valid"
            ),
        ]

    def save(self, *args, **kwargs):
        self.phone = normalize_phone(self.phone)
        super().save(*args, **kwargs)

    def set_code(self, code):
        if not re.fullmatch(r"[0-9]{6}", code):
            raise ValidationError("Код должен состоять из шести цифр.")
        self.code_digest = self._digest(code)

    def matches_code(self, code):
        return isinstance(code, str) and bool(re.fullmatch(r"[0-9]{6}", code)) and constant_time_compare(
            self.code_digest, self._digest(code)
        )

    def _digest(self, code):
        if not settings.SMS_CODE_SECRET:
            raise ImproperlyConfigured("Set SMS_CODE_SECRET before issuing SMS codes")
        payload = f"{self.pk}:{normalize_phone(self.phone)}:{self.purpose}:{code}"
        return salted_hmac(
            "accounts.phone_challenge", payload, secret=settings.SMS_CODE_SECRET, algorithm="sha256"
        ).hexdigest()
