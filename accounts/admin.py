from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import UserChangeForm

from .models import Profile, User


class PhoneUserChangeForm(UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"

    def clean(self):
        data = super().clean()
        if (data.get("role") == User.Role.ADMIN) != bool(data.get("is_staff")):
            self.add_error("is_staff", "Доступ к админке требуется только для роли администратора.")
        if data.get("is_superuser") and not data.get("is_staff"):
            self.add_error("is_superuser", "Суперпользователю нужен доступ к админке.")
        if self.instance.is_demo and (data.get("is_staff") or data.get("role") != self.instance.role):
            self.add_error("role", "Роль демо-пользователя менять нельзя.")
        if (not self.instance.phone_verified_at and data.get("role") != self.instance.role
                and data.get("role") in (User.Role.TEACHER, User.Role.ADMIN)):
            self.add_error("role", "Сначала пользователь должен подтвердить телефон.")
        return data


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    form = PhoneUserChangeForm
    list_display = ("phone", "role", "is_active", "is_staff", "phone_verified_at")
    list_filter = ("role", "is_demo", "is_active", "is_staff", "is_superuser")
    ordering = ("phone",)
    search_fields = ("phone",)
    readonly_fields = ("phone", "phone_verified_at", "last_login", "date_joined")
    fieldsets = (
        (None, {"fields": ("phone", "password", "phone_verified_at")}),
        ("Доступ", {"fields": ("role", "is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Даты", {"fields": ("last_login", "date_joined")}),
    )

    def has_add_permission(self, request):
        return False


admin.site.site_header = "ПрофТест · СГУГиТ"
admin.site.site_title = "ПрофТест"
admin.site.index_title = "Управление платформой"


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("last_name", "first_name", "user")
    search_fields = ("last_name", "first_name", "user__phone")
