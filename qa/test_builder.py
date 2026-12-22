import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from assessments.models import Attempt, BankQuestion, Test as Assessment
from assessments.services import DIRECTIONS, copy_question


pytestmark = pytest.mark.django_db


def account(number, role=User.Role.TEACHER, demo=False):
    return User.objects.create_user(
        f"+120255501{number:02}", role=role, phone_verified_at=timezone.now(), is_demo=demo,
    )


def question_data(prompt="Что интереснее?"):
    data = {"prompt": prompt, "topic": "Экспедиция"}
    for i, key in enumerate(DIRECTIONS, 1):
        data[f"text{i}"] = f"Ответ {i}"
        data[f"key{i}"] = key
    return data


@pytest.fixture
def teacher(client):
    author = account(31)
    client.force_login(author)
    return author


@pytest.fixture
def item(teacher, client):
    assert client.post(reverse("bank_create"), question_data()).url == reverse("bank")
    return teacher.bank_questions.get()


@pytest.fixture
def draft(teacher, item):
    test = Assessment.objects.create(title="Тест", created_by=teacher)
    copy_question(item, test, 1)
    return test


def test_bank_validation_and_save_from_test(client, teacher, draft):
    question = draft.questions.get()
    url = reverse("bank_save", args=[question.pk])
    page = client.get(url)
    form = page.context["form"]
    assert form.initial["prompt"] == question.prompt
    assert form["text1"].value() == question.choices.first().text
    assert form["key1"].value() == "tech"
    assert not form["is_shared"].value()
    for invalid in ({"text1": "  "}, {"text1": " ответ 2 "}, {"key4": "other"}):
        page = client.post(url, {**question_data(), **invalid})
        assert page.context["form"].errors
    assert teacher.bank_questions.count() == 1
    data = question_data("Другой текст")
    assert client.post(url, data).url == reverse("edit_test", args=[draft.pk])
    assert teacher.bank_questions.get(prompt=data["prompt"]).choices.count() == 4
    assert draft.questions.get().prompt == question.prompt


def test_only_shared_questions_are_copied_and_only_the_author_can_edit(client, teacher, item):
    other = account(32)
    client.force_login(other)
    bank = reverse("bank")
    data = {"title": "Тест коллеги", "questions": [item.pk]}
    assert not client.get(bank).context["items"]
    assert client.post(bank, data).status_code == 200
    assert not Assessment.objects.exists()
    edit = reverse("bank_edit", args=[item.pk])
    status = reverse("bank_status", args=[item.pk])
    client.force_login(teacher)
    assert client.post(edit, {**question_data(), "is_shared": "on"}).status_code == 302
    client.force_login(other)
    assert list(client.get(bank).context["items"]) == [item]
    assert client.post(edit, question_data("Подмена")).status_code == 404
    assert client.post(status, {"action": "archive"}).status_code == 404
    assert client.post(bank, data).status_code == 302
    draft = other.authored_tests.get()
    client.force_login(teacher)
    assert client.post(edit, {**question_data("Новый текст"), "key1": "people", "text1": "Другой"}).status_code == 302
    assert client.post(status, {"action": "archive"}).status_code == 302
    assert not client.get(bank).context["items"]
    assert list(client.get(bank, {"archive": 1}).context["items"]) == [item]
    assert client.get(edit).status_code == 404
    assert client.post(status, {"action": "restore"}).status_code == 302
    client.force_login(other)
    assert not client.get(bank).context["items"]
    question = draft.questions.get()
    assert question.prompt == item.prompt
    assert question.choices.count() == 4
    assert question.choices.first().text == "Ответ 1"
    assert question.choices.first().weights == {"tech": 1}


def test_invalid_selection_is_atomic_and_repeated_import_skips_duplicates(client, teacher, item, draft):
    url = reverse("add_from_bank", args=[draft.pk])
    assert client.post(reverse("bank_create"), question_data("Второй")).status_code == 302
    second = teacher.bank_questions.get(prompt="Второй")
    for author in (account(33), account(34, demo=True)):
        foreign = BankQuestion.objects.create(created_by=author, prompt="Чужой", is_shared=author.is_demo)
        assert foreign not in client.get(url).context["items"]
        assert client.post(url, {"questions": [second.pk, foreign.pk]}).status_code == 200
    assert client.post(url, {"questions": ["строка"]}).status_code == 400
    assert client.post(url, {}).status_code == 200
    assert draft.questions.count() == 1
    for _ in range(2):
        assert client.post(url, {"questions": [item.pk, second.pk, second.pk]}).status_code == 302
    assert list(draft.questions.values_list("position", "prompt")) == [(1, item.prompt), (2, "Второй")]
    second.choices.first().delete()
    assert client.post(reverse("bank"), {"title": "Сбой", "questions": [item.pk, second.pk]}).status_code == 200
    assert Assessment.objects.count() == 1


def test_order_preview_and_removal_are_scoped_to_draft(client, item, draft):
    first = draft.questions.get()
    second = copy_question(item, draft, 2)
    third = copy_question(item, draft, 3)
    url = reverse("edit_test", args=[draft.pk])
    for ids in ([first.pk], [first.pk, second.pk, second.pk], [first.pk, second.pk, 0]):
        assert client.post(url, {"title": "Не сохранять", "order": ids}).status_code == 400
    draft.refresh_from_db()
    assert draft.title == "Тест"
    assert list(draft.questions.all()) == [first, second, third]
    assert client.post(url, {"title": "Порядок", "order": [third.pk, first.pk, second.pk]}).status_code == 302
    draft.refresh_from_db()
    assert draft.title == "Порядок"
    preview = reverse("preview", args=[draft.pk])
    assert list(client.get(preview).context["questions"]) == [third, first, second]
    assert client.post(preview).status_code == 405
    assert not Attempt.objects.exists()
    remove = reverse("remove_question", args=[draft.pk, first.pk])
    assert client.get(remove).status_code == 200
    assert draft.questions.count() == 3
    assert client.post(remove).status_code == 302
    assert list(draft.questions.values_list("pk", "position")) == [(third.pk, 1), (second.pk, 2)]
    assert item.choices.count() == 4


def test_access_for_student_and_another_teacher(client, item, draft):
    q = draft.questions.get()
    urls = [
        ("get", "preview", [draft.pk]), ("get", "bank_save", [q.pk]),
        ("post", "remove_question", [draft.pk, q.pk]),
        ("post", "add_from_bank", [draft.pk]), ("post", "edit_test", [draft.pk]),
    ]
    for user, code in [(account(35, User.Role.STUDENT), 403), (account(36), 404)]:
        client.force_login(user)
        for method, name, args in urls:
            response = getattr(client, method)(reverse(name, args=args), {"action": "archive"})
            assert response.status_code == code
        if code == 403:
            for name, args in [("bank", []), ("bank_create", []), ("bank_status", [item.pk])]:
                assert client.post(reverse(name, args=args)).status_code == 403
    assert draft.questions.count() == 1


def test_archive_stops_new_starts_keeps_history_and_restores_hidden(client, teacher, draft, item):
    question = draft.questions.get()
    edit = reverse("edit_test", args=[draft.pk])
    start = reverse("start", args=[draft.pk])
    student = account(37, User.Role.STUDENT)
    new_student = account(38, User.Role.STUDENT)

    def assert_locked():
        assert client.post(edit, {"title": "Подмена", "order": [question.pk]}).status_code == 403
        for name, args in [("remove_question", [draft.pk, question.pk]),
                           ("add_from_bank", [draft.pk]), ("add_question", [draft.pk])]:
            assert client.post(reverse(name, args=args), {"questions": [item.pk]}).status_code == 403

    assert client.post(edit, {"action": "publish", "title": "Обновлённый"}).status_code == 302
    draft.refresh_from_db()
    assert draft.title == "Обновлённый" and draft.is_published
    assert_locked()
    client.force_login(student)
    assert client.post(start).status_code == 302
    attempt = draft.attempts.get()
    client.force_login(teacher)
    assert client.post(edit, {"action": "archive"}).status_code == 302
    assert not client.get(reverse("teacher")).context["tests"]
    assert client.get(reverse("teacher"), {"archive": 1}).context["tests"] == [draft]
    assert client.post(edit, {"action": "publish"}).status_code == 403
    assert_locked()
    client.force_login(new_student)
    assert client.post(start).status_code == 404
    client.force_login(student)
    assert client.post(start).url == reverse("take", args=[attempt.pk, 1])
    assert client.post(reverse("take", args=[attempt.pk, 1]), {"choice": question.choices.first().pk}).status_code == 302
    client.force_login(teacher)
    assert client.get(reverse("teacher")).context["summary"]["attempts"] == 1
    assert client.post(edit, {"action": "restore"}).status_code == 302
    draft.refresh_from_db()
    assert not draft.is_archived and not draft.is_published
    assert_locked()
    assert draft.attempts.get().result.scores["tech"] == 1


def test_last_removal_and_invalid_publish_preserve_draft(client, draft, item):
    url = reverse("bank")
    selected = {"questions": [item.pk], "title": " "}
    assert client.post(url, selected).context["form"].errors
    assert client.post(url + "?archive=1", selected).status_code == 403
    assert client.post(reverse("bank_status", args=[item.pk]), {"action": "other"}).status_code == 400
    edit = reverse("edit_test", args=[draft.pk])
    response = client.post(edit, {"action": "publish", "title": ""})
    assert response.context["form"].errors
    remove = reverse("remove_question", args=[draft.pk, draft.questions.get().pk])
    assert client.post(remove).status_code == 302
    assert not draft.questions.exists()
    page = client.post(edit, {"action": "publish", "title": "Новое имя"})
    assert page.context["form"]["title"].value() == "Новое имя"
    draft.refresh_from_db()
    assert not draft.is_published


def test_demo_bank_keeps_teacher_edits_on_repeated_seed(settings):
    settings.DEBUG = True
    call_command("seed_demo", verbosity=0)
    assert BankQuestion.objects.count() == 15
    first = BankQuestion.objects.first()
    first.topic = "Моя тема"
    first.is_archived = True
    first.save()
    call_command("seed_demo", verbosity=0)
    first.refresh_from_db()
    assert first.topic == "Моя тема" and first.is_archived
    assert BankQuestion.objects.count() == 15
