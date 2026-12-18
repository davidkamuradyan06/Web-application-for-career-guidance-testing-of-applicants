from typing import Protocol

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class SmsGateway(Protocol):
    def send_code(self, phone: str, code: str) -> None: ...


class ConsoleSmsGateway:
    def send_code(self, phone: str, code: str) -> None:
        if not settings.DEBUG or settings.SMS_BACKEND != "console":
            raise ImproperlyConfigured("Console SMS is disabled")
        print(f"[LOCAL TEST ONLY] SMS to ***{phone[-4:]}: {code}")


def get_sms_gateway() -> SmsGateway:
    if settings.SMS_BACKEND == "console":
        return ConsoleSmsGateway()
    raise ImproperlyConfigured("No SMS backend is enabled")
