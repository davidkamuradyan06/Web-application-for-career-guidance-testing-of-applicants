from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm

from .models import Profile, User
from .phones import normalize_phone


class UserCreationForm(AdminUserCreationForm):
    class Meta(AdminUserCreationForm.Meta):
        model = User
        fields = ("phone",)

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])


class PhoneUserChangeForm(UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    add_form = UserCreationForm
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
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("phone", "password1", "password2")}),)

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ("phone_verified_at", "last_login", "date_joined")
        return super().get_readonly_fields(request, obj)


admin.site.site_header = "ПрофТест · СГУГиТ"
admin.site.site_title = "ПрофТест"
admin.site.index_title = "Управление платформой"


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("last_name", "first_name", "user")
    search_fields = ("last_name", "first_name", "user__phone")
