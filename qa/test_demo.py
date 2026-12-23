from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from accounts.demo import DEMO_PHONES
from accounts.models import User
from assessments.models import Attempt, Test as Assessment
from awards.models import Award


@pytest.mark.django_db
def test_disabled_demo_has_no_side_effects(settings):
    settings.DEBUG = False
    with pytest.raises(CommandError, match="DEBUG=True"):
        call_command("seed_demo")
    assert not User.objects.exists()
    assert not Assessment.objects.exists()


@pytest.mark.django_db
def test_demo_phone_conflict_rolls_back_seed(settings):
    settings.DEBUG = True
    ordinary = User.objects.create_user(DEMO_PHONES["student"])
    with pytest.raises(CommandError, match="Конфликт"):
        call_command("seed_demo")
    assert User.objects.get() == ordinary
    ordinary.refresh_from_db()
    assert not ordinary.is_demo
    assert not Assessment.objects.exists()
    assert not Award.objects.exists()


@pytest.mark.django_db
def test_demo_entry_from_home_starts_selected_test(client, settings):
    settings.DEBUG = True
    call_command("seed_demo", verbosity=0)
    selected = client.get(reverse("home")).context["tests"][1]
    url = reverse("demo", args=["student"])
    page = client.post(url, {"test": selected.pk}, follow=True)
    attempt = Attempt.objects.get(submitted_at=None)
    assert attempt.student.is_demo
    assert attempt.test == selected
    assert page.context["question"] == selected.questions.first()
    assert page.context["current"] == 1


@pytest.mark.django_db
def test_seed_preserves_changed_demo_with_history(settings):
    settings.DEBUG = True
    call_command("seed_demo", verbosity=0)
    question = Assessment.objects.first().questions.first()
    question.prompt = "Сохранённая редакция"
    question.save()
    serials = set(Award.objects.values_list("serial", flat=True))
    warnings = StringIO()
    call_command("seed_demo", verbosity=0, stderr=warnings)
    assert "Оставлен без изменений" in warnings.getvalue()
    question.refresh_from_db()
    assert question.prompt == "Сохранённая редакция"
    assert Assessment.objects.count() == Attempt.objects.count() == 3
    assert set(Award.objects.values_list("serial", flat=True)) == serials
