from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import make_password
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from assessments.services import start_or_resume
from .demo import DEMO_PHONES
from .forms import CodeForm, LoginForm, PasswordForm, ProfileForm
from .models import PhoneChallenge, User
from .verification import confirm, issue


def ui_settings(request):
    return {"demo_enabled": settings.DEBUG, "console_sms": settings.DEBUG and settings.SMS_BACKEND == "console"}


@require_POST
def demo(request, role):
    if not settings.DEBUG or role not in DEMO_PHONES:
        raise Http404
    user = get_object_or_404(User, phone=DEMO_PHONES[role], role=role, is_demo=True,
                             is_active=True, is_staff=False, is_superuser=False, phone_verified_at__isnull=False)
    login(request, user)
    test_id = request.POST.get("test", "")
    if role == "student" and test_id.isdecimal() and len(test_id) <= 18:
        return redirect("take", *start_or_resume(user, int(test_id)))
    return redirect("dashboard")


@sensitive_post_parameters("password", "repeat", "code")
def access(request, mode):
    if request.user.is_authenticated:
        return redirect("dashboard")
    pending = request.session.get("pending")
    if mode == "verify" and not pending:
        return redirect("register")
    forms = {"login": LoginForm, "register": PasswordForm, "reset": PasswordForm, "verify": CodeForm}
    titles = {"login": "Вход в аккаунт", "register": "Регистрация",
              "reset": "Восстановление доступа", "verify": "Подтвердите номер"}
    form = forms[mode](request.POST if request.method == "POST" else None)
    if mode == "reset":
        form.fields["password"].label = "Новый пароль"
    if mode == "verify" and request.method == "POST" and "resend" in request.POST:
        form = CodeForm()
        try:
            pending["id"], warning = issue(pending["phone"], pending["purpose"])
            request.session["pending"] = pending
            if warning:
                messages.error(request, warning)
            else:
                messages.success(request, "Новый код создан.")
            return redirect("verify")
        except ValueError as exc:
            messages.error(request, str(exc))
    elif form.is_valid():
        data = form.cleaned_data
        if mode == "login":
            user = authenticate(request, phone=data["phone"], password=data["password"])
            if user and not user.is_demo:
                login(request, user)
                request.session.pop("pending", None)
                return redirect("dashboard")
            form.add_error(None, "Проверьте номер телефона и пароль.")
        elif mode == "verify":
            error = confirm(pending, data["code"])
            if not error:
                request.session.pop("pending")
                messages.success(request, "Номер подтверждён. Войдите с вашим паролем.")
                return redirect("login")
            form.add_error("code", error)
        else:
            purpose = (PhoneChallenge.Purpose.REGISTER if mode == "register"
                       else PhoneChallenge.Purpose.RESET_PASSWORD)
            try:
                challenge_id, warning = issue(data["phone"], purpose)
            except ValueError as exc:
                form.add_error(None, str(exc))
            else:
                request.session["pending"] = {"id": challenge_id, "phone": data["phone"],
                                              "purpose": purpose, "hash": make_password(data["password"])}
                if warning:
                    messages.error(request, warning)
                return redirect("verify")
    return render(request, "access.html", {"mode": mode, "form": form, "title": titles[mode],
                                            "last_digits": pending["phone"][-4:] if pending else ""})


@login_required
def dashboard(request):
    if request.user.role == User.Role.ADMIN:
        return redirect("admin:index") if request.user.is_staff else redirect("home")
    return redirect("teacher" if request.user.role == User.Role.TEACHER else "student")


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=getattr(request.user, "profile", None))
    if request.method == "POST" and form.is_valid():
        profile = form.save(commit=False)
        profile.user = request.user
        profile.save()
        messages.success(request, "Профиль сохранён.")
        return redirect("dashboard")
    return render(request, "form.html", {"form": form, "title": "Мой профиль", "back": "dashboard"})
