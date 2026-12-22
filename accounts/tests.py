from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import authenticate
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import PhoneChallenge, Profile, User


class AccountTests(TestCase):
    def test_phone_authentication_requires_confirmation(self):
        user = User.objects.create_user("+7 (900) 000-00-01", "local-test-password")
        self.assertEqual(connection.vendor, "postgresql")
        self.assertEqual(user.phone, "+79000000001")
        self.assertNotEqual(user.password, "local-test-password")
        self.assertIsNone(authenticate(phone=user.phone, password="local-test-password"))

        user.phone_verified_at = timezone.now()
        user.save(update_fields=["phone_verified_at"])
        self.assertEqual(
            authenticate(phone="+7 (900) 000-00-01", password="local-test-password"), user
        )
        Profile.objects.create(user=user, first_name="Иван", last_name="Иванов")
        self.assertEqual(user.profile.last_name, "Иванов")

        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user("+7 900 000 00 01")

    def test_local_superuser_can_open_django_admin(self):
        user = User.objects.create_superuser("+79000000002", "local-admin-password")
        self.assertEqual(user.role, User.Role.ADMIN)
        response = self.client.post(
            "/admin/login/", {"username": user.phone, "password": "local-admin-password"}
        )
        self.assertRedirects(response, "/admin/")

    @override_settings(SMS_CODE_SECRET="test-only-key")
    def test_challenge_persists_a_digest_bound_to_the_request(self):
        challenge = PhoneChallenge(
            phone="+79000000001",
            purpose=PhoneChallenge.Purpose.REGISTER,
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        challenge.set_code("123456")
        challenge.save()
        challenge.refresh_from_db()
        self.assertNotEqual(challenge.code_digest, "123456")
        self.assertTrue(challenge.matches_code("123456"))
        self.assertFalse(challenge.matches_code("654321"))
        challenge.purpose = PhoneChallenge.Purpose.RESET_PASSWORD
        self.assertFalse(challenge.matches_code("123456"))


@override_settings(DEBUG=True, SMS_BACKEND="console", SMS_CODE_SECRET="local-test")
class RegistrationTests(TestCase):
    @patch("accounts.verification.get_sms_gateway")
    @patch("accounts.verification.secrets.randbelow", return_value=123456)
    def test_registration_and_expired_code(self, random_code, gateway):
        phone = "+12025550134"
        data = {"phone": phone, "password": "Password-32-example", "repeat": "Password-32-example"}
        self.assertRedirects(self.client.post("/register/", data), "/verify/")
        self.assertFalse(User.objects.filter(phone=phone).exists())
        self.client.post("/verify/", {"code": "654321"})
        self.assertEqual(PhoneChallenge.objects.get().failed_attempts, 1)
        self.assertRedirects(self.client.post("/verify/", {"code": "123456"}), "/login/")
        self.assertTrue(User.objects.get(phone=phone).check_password(data["password"]))
        PhoneChallenge.objects.update(created_at=timezone.now() - timedelta(minutes=10))
        reset = self.client.post("/reset/", dict(data, password="Another-password-42", repeat="Another-password-42"))
        self.assertRedirects(reset, "/verify/")
        self.assertEqual(gateway.return_value.send_code.call_count, 2)
        active = PhoneChallenge.objects.get(used_at=None, purpose=PhoneChallenge.Purpose.RESET_PASSWORD)
        self.assertEqual(str(active.pk), self.client.session["pending"]["id"])
        PhoneChallenge.objects.filter(pk=active.pk).update(
            created_at=timezone.now() - timedelta(minutes=10), expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.assertContains(self.client.post("/verify/", {"code": "123456"}), "Срок действия кода")
        self.assertTrue(User.objects.get(phone=phone).check_password(data["password"]))
