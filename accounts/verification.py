import secrets
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from .models import PhoneChallenge, User
from .sms import DeliveryRejected, get_sms_gateway, sms_enabled


def empty_student_accounts():
    # Only unused student records created by the old admin form may finish registration.
    return User.objects.filter(
        role=User.Role.STUDENT, is_active=True, is_staff=False, is_superuser=False,
        is_demo=False, phone_verified_at=None, last_login=None, groups=None,
        user_permissions=None, profile=None, attempts=None, authored_tests=None,
    )


@transaction.atomic(durable=True)
def _reserve_code(phone, purpose):
    # Serialize concurrent requests even when this phone has no challenge yet.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [phone])
    existing = User.objects.filter(phone=phone)
    if purpose == PhoneChallenge.Purpose.REGISTER:
        if existing.exists() and not empty_student_accounts().filter(phone=phone).exists():
            raise ValueError("Номер уже зарегистрирован. Войдите или восстановите пароль.")
    elif not existing.filter(is_demo=False, is_active=True, phone_verified_at__isnull=False,
                             is_staff=False, is_superuser=False, role=User.Role.STUDENT).exists():
        raise ValueError("Для этого номера восстановление недоступно.")

    now = timezone.now()
    recent = PhoneChallenge.objects.filter(phone=phone, created_at__gt=now - timedelta(hours=1))
    if recent.count() >= 5:
        raise ValueError("Достигнут лимит кодов за час. Попробуйте позже.")
    if recent.filter(created_at__gt=now - timedelta(minutes=1)).exists():
        raise ValueError("Повторный запрос доступен через минуту после предыдущего.")
    recent.filter(used_at=None, purpose=purpose).update(used_at=now)
    code = f"{secrets.randbelow(1000000):06d}"
    challenge = PhoneChallenge(phone=phone, purpose=purpose, expires_at=now + timedelta(minutes=5))
    challenge.set_code(code)
    challenge.save()
    return str(challenge.pk), code


def issue(phone, purpose):
    if not sms_enabled():
        raise ValueError("Отправка SMS пока недоступна.")
    gateway = get_sms_gateway()
    # Commit the challenge and release the phone lock before contacting the gateway.
    challenge_id, code = _reserve_code(phone, purpose)
    try:
        gateway.send_code(phone, code)
    except TimeoutError:
        return challenge_id, "Доставка не подтверждена. Если код пришёл, введи его. Повтор доступен через минуту."
    except (DeliveryRejected, OSError):
        PhoneChallenge.objects.filter(pk=challenge_id, used_at=None).update(used_at=timezone.now())
        return challenge_id, "Не удалось отправить код. Через минуту запроси новый."
    return challenge_id, ""


@transaction.atomic
def confirm(pending, code):
    if not sms_enabled():
        return "Подтверждение сейчас недоступно."
    challenge = PhoneChallenge.objects.select_for_update().filter(
        pk=pending["id"], phone=pending["phone"], purpose=pending["purpose"], used_at=None
    ).first()
    now = timezone.now()
    if not challenge or challenge.failed_attempts >= 5 or challenge.expires_at <= now:
        return "Срок действия кода истёк или исчерпаны попытки. Запросите новый код."
    if not challenge.matches_code(code):
        challenge.failed_attempts += 1
        challenge.save(update_fields=["failed_attempts"])
        return f"Неверный код. Осталось попыток — {5 - challenge.failed_attempts}."
    challenge.used_at = now
    challenge.save(update_fields=["used_at"])
    if challenge.purpose == PhoneChallenge.Purpose.REGISTER:
        user, created = User.objects.select_for_update().get_or_create(phone=challenge.phone, defaults={
            "password": pending["hash"], "phone_verified_at": now,
        })
        if not created:
            if not empty_student_accounts().filter(pk=user.pk).exists():
                return "Номер уже зарегистрирован."
            user.password = pending["hash"]
            user.phone_verified_at = now
            user.save(update_fields=["password", "phone_verified_at"])
    else:
        updated = User.objects.filter(phone=challenge.phone, is_demo=False, is_active=True,
                                      is_staff=False, is_superuser=False, role=User.Role.STUDENT,
                                      phone_verified_at__isnull=False).update(password=pending["hash"])
        if not updated:
            return "Восстановление недоступно."
