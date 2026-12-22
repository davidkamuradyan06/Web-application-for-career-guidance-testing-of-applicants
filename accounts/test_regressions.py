from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import PhoneChallenge, User
from .sms import DeliveryRejected


class AdminTests(TestCase):
    def test_admin_cannot_create_unverified_users(self):
        admin = User.objects.create_superuser("+12025550190", "test-admin-only")
        self.client.force_login(admin)
        url = reverse("admin:accounts_user_add")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {}).status_code, 403)
        self.assertEqual(User.objects.count(), 1)

    def test_role_change_requires_consistent_staff_flag(self):
        admin = User.objects.create_superuser("+12025550190", "test-admin-only")
        self.client.force_login(admin)
        user = User.objects.create_user("+12025550189", phone_verified_at=timezone.now())
        url = reverse("admin:accounts_user_change", args=[user.pk])
        response = self.client.post(url, {"role": User.Role.ADMIN, "is_active": "on"})
        self.assertContains(response, "Доступ к админке требуется")
        user.refresh_from_db()
        self.assertEqual(user.role, User.Role.STUDENT)
        self.assertEqual(self.client.post(url, {"role": User.Role.TEACHER, "is_active": "on"}).status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.role, User.Role.TEACHER)
        self.assertFalse(user.is_staff)

    def test_admin_cannot_promote_before_confirmation(self):
        self.client.force_login(User.objects.create_superuser("+12025550190", "test-admin-only"))
        user = User.objects.create_user("+12025550189")
        url = reverse("admin:accounts_user_change", args=[user.pk])
        response = self.client.post(url, {"role": User.Role.TEACHER, "is_active": "on"})
        self.assertContains(response, "Сначала пользователь должен подтвердить телефон")
        user.refresh_from_db()
        self.assertEqual(user.role, User.Role.STUDENT)


@override_settings(DEBUG=True, SMS_BACKEND="console", SMS_CODE_SECRET="local-test")
class DeliveryTests(TransactionTestCase):
    def setUp(self):
        gateway = patch("accounts.verification.get_sms_gateway")
        self.send = gateway.start().return_value.send_code
        self.addCleanup(gateway.stop)
        self.data = {"phone": "+12025550191", "password": "Registration-42!", "repeat": "Registration-42!"}

    def verify(self):
        return self.client.post("/verify/", {"code": self.send.call_args.args[1]})

    def test_unused_unverified_student_can_complete_registration(self):
        user = User.objects.create_user(self.data["phone"], "old-password")
        self.assertRedirects(self.client.post("/register/", self.data), "/verify/")
        user.refresh_from_db()
        self.assertIsNone(user.phone_verified_at)
        self.assertTrue(user.check_password("old-password"))
        self.assertRedirects(self.verify(), "/login/")
        user.refresh_from_db()
        self.assertIsNotNone(user.phone_verified_at)
        self.assertTrue(user.check_password(self.data["password"]))
        self.assertEqual(User.objects.count(), 1)
        self.assertContains(self.client.post("/register/", self.data), "Номер уже зарегистрирован")

    def test_unverified_teacher_is_not_activated_by_registration(self):
        User.objects.create_user(self.data["phone"], role=User.Role.TEACHER)
        self.assertContains(self.client.post("/register/", self.data), "Номер уже зарегистрирован")
        self.send.assert_not_called()

    def test_role_is_rechecked_before_verification(self):
        user = User.objects.create_user(self.data["phone"])
        self.client.post("/register/", self.data)
        user.role = User.Role.TEACHER
        user.save(update_fields=["role"])
        self.assertContains(self.verify(), "Номер уже зарегистрирован")
        user.refresh_from_db()
        self.assertIsNone(user.phone_verified_at)

    def test_timeout_keeps_verification_possible(self):
        self.send.side_effect = TimeoutError()
        self.assertEqual(self.client.get("/register/").status_code, 200)
        response = self.client.post("/register/", self.data, follow=True)
        self.assertContains(response, "Если код пришёл")
        self.assertRedirects(self.verify(), "/login/")
        self.send.assert_called_once()
        self.assertIsNotNone(User.objects.get(phone=self.data["phone"]).phone_verified_at)

    def test_refusal_and_resend(self):
        self.send.side_effect = DeliveryRejected()
        response = self.client.post("/register/", self.data, follow=True)
        self.assertContains(response, "Не удалось отправить код")
        self.assertIsNotNone(PhoneChallenge.objects.get().used_at)
        self.verify()
        self.assertFalse(User.objects.exists())
        self.client.post("/verify/", {"resend": ""})
        self.assertEqual(self.send.call_count, 1)
        PhoneChallenge.objects.update(created_at=timezone.now() - timedelta(minutes=2))
        self.send.side_effect = None
        self.assertRedirects(self.client.post("/verify/", {"resend": ""}), "/verify/")
        self.assertEqual(self.send.call_count, 2)
        self.assertRedirects(self.verify(), "/login/")

    def test_five_errors_exhaust_code(self):
        self.client.post("/register/", self.data)
        incorrect = "000001" if self.send.call_args.args[1] == "000000" else "000000"
        for _ in range(5):
            self.client.post("/verify/", {"code": incorrect})
        self.verify()
        self.assertEqual(PhoneChallenge.objects.get().failed_attempts, 5)
        self.assertFalse(User.objects.exists())

    def test_hourly_limit_includes_delivery_failures(self):
        self.send.side_effect = ConnectionError()
        self.client.post("/register/", self.data)
        for _ in range(4):
            PhoneChallenge.objects.update(created_at=timezone.now() - timedelta(minutes=2))
            self.assertRedirects(self.client.post("/verify/", {"resend": ""}), "/verify/")
        PhoneChallenge.objects.update(created_at=timezone.now() - timedelta(minutes=2))
        response = self.client.post("/verify/", {"resend": ""})
        self.assertContains(response, "Достигнут лимит кодов")
        self.assertEqual(self.send.call_count, 5)
        self.assertFalse(PhoneChallenge.objects.filter(used_at=None).exists())

    def test_reset_and_replay(self):
        user = User.objects.create_user(self.data["phone"], "old-password", phone_verified_at=timezone.now())
        self.assertRedirects(self.client.post("/reset/", self.data), "/verify/")
        pending = self.client.session["pending"]
        self.assertRedirects(self.verify(), "/login/")
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.data["password"]))
        session = self.client.session
        session["pending"] = pending
        session.save()
        self.assertContains(self.verify(), "Срок действия кода")

    @override_settings(DEBUG=False)
    def test_console_disabled_outside_debug(self):
        self.assertContains(self.client.post("/register/", self.data), "Отправка SMS пока недоступна")
        self.send.assert_not_called()
        self.assertFalse(PhoneChallenge.objects.exists())
