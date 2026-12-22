from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse
from django.utils import timezone

from accounts.models import PhoneChallenge, User
from accounts.sms import get_sms_gateway


@pytest.fixture
def registration():
    return {"phone": "+1 (202) 555-0164", "password": "Student-Example-44", "repeat": "Student-Example-44"}


@pytest.fixture
def delivery(settings):
    settings.DEBUG = True
    settings.SMS_BACKEND = "console"
    settings.SMS_CODE_SECRET = "only-for-local-tests"
    with patch("accounts.verification.get_sms_gateway") as gateway:
        yield gateway.return_value.send_code


@pytest.mark.django_db
@pytest.mark.parametrize(
    "field, value",
    [
        ("phone", "invalid"),
        ("phone", "+12345"),
        ("phone", "+7900123456"),
        ("password", "short"),
        ("repeat", "Different-Example-48"),
    ],
    ids=["phone-format", "phone-short", "phone-ru-length", "password-weak", "password-mismatch"],
)
def test_invalid_registration_does_not_send_code(client, registration, delivery, field, value):
    registration[field] = value
    if field == "password":
        registration["repeat"] = value
    page = client.post(reverse("register"), registration)
    assert page.status_code == 200
    assert field in page.context["form"].errors
    delivery.assert_not_called()
    assert not PhoneChallenge.objects.exists()
    assert not User.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_signup_login_and_profile(client, registration, delivery):
    response = client.post(reverse("register"), registration)
    assert response.url == reverse("verify")
    delivery.assert_called_once()
    phone, code = delivery.call_args.args
    assert phone == "+12025550164"
    assert not User.objects.exists()

    response = client.post(reverse("verify"), {"code": code})
    assert response.url == reverse("login")
    assert "pending" not in client.session
    user = User.objects.get(phone=phone)
    assert user.phone_verified_at is not None
    assert user.role == User.Role.STUDENT

    login = {"phone": registration["phone"], "password": registration["password"]}
    rejected = client.post(reverse("login"), dict(login, password="wrong-password"))
    assert rejected.context["form"].non_field_errors()
    assert "_auth_user_id" not in client.session
    page = client.post(reverse("login"), login, follow=True)
    assert page.redirect_chain == [(reverse("dashboard"), 302), (reverse("student"), 302)]
    assert page.wsgi_request.user == user
    assert client.get(reverse("register")).url == reverse("dashboard")

    data = {"first_name": "Иван", "last_name": "Тестов"}
    assert client.post(reverse("profile"), data).url == reverse("dashboard")
    updated = client.post(reverse("profile"), dict(data, first_name="Пётр"), follow=True)
    assert "Пётр" in updated.content.decode()
    assert user.profile.first_name == "Пётр"
    client.post(reverse("logout"))
    assert client.get(reverse("verify")).url == reverse("register")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("seconds, accepted", [(-1, True), (0, False), (1, False)])
def test_code_expiry_boundary(client, registration, delivery, seconds, accepted):
    client.post(reverse("register"), registration)
    challenge = PhoneChallenge.objects.get()
    moment = challenge.expires_at + timedelta(seconds=seconds)
    with patch("accounts.verification.timezone") as clock:
        clock.now.return_value = moment
        response = client.post(reverse("verify"), {"code": delivery.call_args.args[1]})
    assert User.objects.filter(phone=challenge.phone).exists() is accepted
    challenge.refresh_from_db()
    if accepted:
        assert response.url == reverse("login")
        assert challenge.used_at == moment
    else:
        assert "Срок действия кода" in response.content.decode()
        assert challenge.used_at is None


@pytest.mark.django_db(transaction=True)
def test_resend_invalidates_previous_code(client, registration, delivery):
    with patch("accounts.verification.secrets.randbelow", side_effect=[123, 456]):
        client.post(reverse("register"), registration)
        first = PhoneChallenge.objects.get()
        with patch("accounts.verification.timezone") as clock:
            clock.now.return_value = first.created_at + timedelta(seconds=59)
            client.post(reverse("verify"), {"resend": ""})
            delivery.assert_called_once()
            clock.now.return_value += timedelta(seconds=1)
            assert client.post(reverse("verify"), {"resend": ""}).url == reverse("verify")
            first.refresh_from_db()
            assert first.used_at is not None
            assert delivery.call_count == 2
            old, new = [call.args[1] for call in delivery.call_args_list]
            assert len(old) == len(new) == 6 and old != new
            assert client.post(reverse("verify"), {"code": old}).status_code == 200
            assert not User.objects.exists()
            assert client.post(reverse("verify"), {"code": new}).url == reverse("login")


def test_local_gateway_masks_number_and_requires_debug(settings):
    settings.DEBUG = True
    settings.SMS_BACKEND = "console"
    settings.SMS_CODE_SECRET = "local-test"
    gateway = get_sms_gateway()
    with patch("builtins.print") as output:
        gateway.send_code("+12025550164", "123456")
        output.assert_called_once()
        message = output.call_args.args[0]
        assert "LOCAL TEST ONLY" in message and "***0164" in message
        assert "+12025550164" not in message
        settings.DEBUG = False
        with pytest.raises(ImproperlyConfigured):
            gateway.send_code("+12025550164", "123456")
        with pytest.raises(ImproperlyConfigured):
            get_sms_gateway()
        output.assert_called_once()


@pytest.mark.django_db(transaction=True)
def test_console_code_is_rejected_if_debug_was_disabled(client, registration, delivery, settings):
    client.post(reverse("register"), registration)
    settings.DEBUG = False
    response = client.post(reverse("verify"), {"code": delivery.call_args.args[1]})
    assert "Подтверждение сейчас недоступно" in response.content.decode()
    assert not User.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_password_reset_checks_student_role_again(client, registration, delivery):
    user = User.objects.create_user(registration["phone"], phone_verified_at=timezone.now())
    old_hash = user.password
    assert client.post(reverse("reset"), registration).url == reverse("verify")
    user.role = User.Role.TEACHER
    user.save(update_fields=["role"])
    response = client.post(reverse("verify"), {"code": delivery.call_args.args[1]})
    assert "Восстановление недоступно" in response.content.decode()
    user.refresh_from_db()
    assert user.password == old_hash
    page = client.post(reverse("reset"), registration)
    assert "Для этого номера восстановление недоступно" in page.content.decode()
    delivery.assert_called_once()
