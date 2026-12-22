from typing import Protocol

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class DeliveryRejected(Exception):
    """Explicit refusal by the provider. Timeouts use TimeoutError."""


class SmsGateway(Protocol):
    def send_code(self, phone: str, code: str) -> None: ...


class ConsoleSmsGateway:
    def send_code(self, phone: str, code: str) -> None:
        if not settings.DEBUG or settings.SMS_BACKEND != "console":
            raise ImproperlyConfigured("Console SMS is disabled")
        print(f"[LOCAL TEST ONLY] SMS to ***{phone[-4:]}: {code}")


def sms_enabled():
    return settings.SMS_BACKEND == "console" and settings.DEBUG and bool(settings.SMS_CODE_SECRET)


def get_sms_gateway() -> SmsGateway:
    if sms_enabled():
        return ConsoleSmsGateway()
    raise ImproperlyConfigured("No SMS backend is enabled")
