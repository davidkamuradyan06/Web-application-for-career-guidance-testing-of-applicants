from django import forms
from django.contrib.auth.password_validation import validate_password

from .models import Profile
from .phones import normalize_phone


class LoginForm(forms.Form):
    phone = forms.CharField(label="Номер телефона", widget=forms.TextInput(attrs={
        "type": "tel", "placeholder": "+7 (___) ___-__-__", "autocomplete": "tel",
    }))
    password = forms.CharField(label="Пароль", strip=False, max_length=128,
                               widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data["phone"])
        if len(phone) < 9 or (phone.startswith("+7") and len(phone) != 12):
            raise forms.ValidationError("Проверьте количество цифр в номере.")
        return phone


class PasswordForm(LoginForm):
    password = forms.CharField(label="Пароль", strip=False, max_length=128, validators=[validate_password],
                               widget=forms.PasswordInput(attrs={"placeholder": "Минимум 8 символов",
                                                                "autocomplete": "new-password"}))
    repeat = forms.CharField(label="Повторите пароль", strip=False,
                             widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def clean_repeat(self):
        value = self.cleaned_data["repeat"]
        if "password" in self.cleaned_data and value != self.cleaned_data["password"]:
            raise forms.ValidationError("Пароли не совпадают.")
        return value


class CodeForm(forms.Form):
    code = forms.RegexField(r"^[0-9]{6}$", label="Код подтверждения",
                            error_messages={"invalid": "Введите шесть цифр."},
                            widget=forms.TextInput(attrs={"inputmode": "numeric", "maxlength": 6,
                                                         "autocomplete": "one-time-code"}))


class ProfileForm(forms.ModelForm):
    class Meta:
        model = Profile
        fields = ["first_name", "last_name", "patronymic"]
        labels = {"first_name": "Имя", "last_name": "Фамилия", "patronymic": "Отчество (необязательно)"}
