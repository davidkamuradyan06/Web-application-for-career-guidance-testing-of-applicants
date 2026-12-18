from django.conf import settings
from django.contrib.auth.backends import ModelBackend


class PhoneBackend(ModelBackend):
    def user_can_authenticate(self, user):
        if user.is_demo and (not settings.DEBUG or user.is_staff or user.is_superuser):
            return False
        return super().user_can_authenticate(user) and (
            user.phone_verified_at is not None or (user.is_staff and user.is_superuser)
        )
