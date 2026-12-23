from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.core.management import call_command
from django.db import connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from assessments.builder import BANK_PAGE_SIZE
from assessments.models import Attempt, BankQuestion, Test as Assessment
from assessments.services import DIRECTIONS, copy_question


pytestmark = pytest.mark.django_db


def account(number, role=User.Role.TEACHER, demo=False):
    return User.objects.create_user(
        f"+120255501{number:02}", role=role, phone_verified_at=timezone.now(), is_demo=demo,
    )


def post_current(client, url, obj, data=None):
    obj.refresh_from_db()
    return client.post(url, {**(data or {}), "revision": obj.revision})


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
    saved = teacher.bank_questions.get(prompt=data["prompt"])
    assert str(saved) == data["prompt"]
    assert saved.choices.count() == 4
    assert draft.questions.get().prompt == question.prompt


def test_only_shared_questions_are_copied_and_only_the_author_can_edit(client, teacher, item):
    other = account(32)
    client.force_login(other)
    bank = reverse("bank")
    data = {"title": "Тест коллеги", "questions": [item.selection_key]}
    assert not client.get(bank).context["items"]
    assert client.post(bank, data).status_code == 409
    assert not Assessment.objects.exists()
    edit = reverse("bank_edit", args=[item.pk])
    status = reverse("bank_status", args=[item.pk])
    client.force_login(teacher)
    assert post_current(client, edit, item, {**question_data(), "is_shared": "on"}).status_code == 302
    item.refresh_from_db()
    data["questions"] = [item.selection_key]
    client.force_login(other)
    assert list(client.get(bank).context["items"]) == [item]
    assert client.post(edit, question_data("Подмена")).status_code == 404
    assert client.post(status, {"action": "archive"}).status_code == 404
    assert client.post(bank, data).status_code == 302
    draft = other.authored_tests.get()
    client.force_login(teacher)
    changed = {**question_data("Новый текст"), "key1": "people", "text1": "Другой"}
    assert post_current(client, edit, item, changed).status_code == 302
    assert post_current(client, status, item, {"action": "archive"}).status_code == 302
    assert not client.get(bank).context["items"]
    assert list(client.get(bank, {"archive": 1}).context["items"]) == [item]
    assert client.get(edit).status_code == 404
    assert post_current(client, status, item, {"action": "restore"}).status_code == 302
    client.force_login(other)
    assert not client.get(bank).context["items"]
    question = draft.questions.get()
    assert question.prompt == "Что интереснее?"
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
        keys = [second.selection_key, foreign.selection_key]
        assert post_current(client, url, draft, {"questions": keys}).status_code == 409
    assert post_current(client, url, draft, {"questions": ["строка"]}).status_code == 400
    assert post_current(client, url, draft).status_code == 200
    assert draft.questions.count() == 1
    for _ in range(2):
        keys = [item.selection_key, second.selection_key, second.selection_key]
        assert post_current(client, url, draft, {"questions": keys}).status_code == 302
    assert list(draft.questions.values_list("position", "prompt")) == [(1, item.prompt), (2, "Второй")]
    second.choices.first().delete()
    assert client.post(reverse("bank"), {"title": "Сбой", "questions": keys}).status_code == 409
    assert Assessment.objects.count() == 1


def test_order_preview_and_removal_are_scoped_to_draft(client, item, draft):
    first = draft.questions.get()
    second = copy_question(item, draft, 2)
    third = copy_question(item, draft, 3)
    url = reverse("edit_test", args=[draft.pk])
    for ids in ([first.pk], [first.pk, second.pk, second.pk], [first.pk, second.pk, 0]):
        assert post_current(client, url, draft, {"title": "Не сохранять", "order": ids}).status_code == 400
    draft.refresh_from_db()
    assert draft.title == "Тест"
    assert list(draft.questions.all()) == [first, second, third]
    assert post_current(client, url, draft, {"title": "Порядок", "order": [third.pk, first.pk, second.pk]}).status_code == 302
    draft.refresh_from_db()
    assert draft.title == "Порядок"
    preview = reverse("preview", args=[draft.pk])
    assert list(client.get(preview).context["questions"]) == [third, first, second]
    assert client.post(preview).status_code == 405
    assert not Attempt.objects.exists()
    remove = reverse("remove_question", args=[draft.pk, first.pk])
    assert client.get(remove).status_code == 200
    assert draft.questions.count() == 3
    assert post_current(client, remove, draft).status_code == 302
    assert list(draft.questions.values_list("pk", "position")) == [(third.pk, 1), (second.pk, 2)]
    assert item.choices.count() == 4


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("change", [{"key1": "people"}, {"text2": "Другой ответ"}])
def test_conflicting_bank_duplicates_cancel_entire_import(client, teacher, item, draft, existing, change):
    data = {**question_data("ЧТО интереснее?"), **change}
    assert client.post(reverse("bank_create"), data).status_code == 302
    conflict = teacher.bank_questions.get(prompt=data["prompt"])
    assert client.post(reverse("bank_create"), question_data("Ещё один вопрос")).status_code == 302
    extra = teacher.bank_questions.get(prompt="Ещё один вопрос")
    payload = {"questions": [extra.selection_key, conflict.selection_key], "title": "Сборка"}
    if existing:
        page = post_current(client, reverse("add_from_bank", args=[draft.pk]), draft, payload)
    else:
        payload["questions"].append(item.selection_key)
        page = client.post(reverse("bank"), payload)
    assert page.status_code == 409
    assert "одинаков" in page.content.decode().lower()
    assert page.context["selected"] == set(payload["questions"])
    assert Assessment.objects.count() == 1
    assert draft.questions.get().choices.first().weights == {"tech": 1}
    assert Assessment.objects.get().revision == draft.revision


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


def test_equivalent_questions_are_copied_once_without_changing_existing_draft(client, teacher, item):
    client.post(reverse("bank_create"), question_data(item.prompt.upper()))
    data = {"title": "Без повторов", "questions": [q.selection_key for q in teacher.bank_questions.all()]}
    assert client.post(reverse("bank"), data).status_code == 302
    draft = teacher.authored_tests.get()
    revision = draft.revision
    assert post_current(client, reverse("add_from_bank", args=[draft.pk]), draft, data).status_code == 302
    draft.refresh_from_db()
    assert draft.revision == revision
    assert draft.questions.get().choices.count() == 4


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

    assert post_current(client, edit, draft, {"action": "publish", "title": "Обновлённый"}).status_code == 302
    draft.refresh_from_db()
    assert draft.title == "Обновлённый" and draft.is_published
    assert_locked()
    client.force_login(student)
    assert client.post(start).status_code == 302
    attempt = draft.attempts.get()
    client.force_login(teacher)
    assert post_current(client, edit, draft, {"action": "archive"}).status_code == 302
    assert not client.get(reverse("teacher")).context["tests"]
    assert client.get(reverse("teacher"), {"archive": 1}).context["tests"] == [draft]
    assert post_current(client, edit, draft, {"action": "publish"}).status_code == 403
    assert_locked()
    client.force_login(new_student)
    assert client.post(start).status_code == 404
    client.force_login(student)
    assert client.post(start).url == reverse("take", args=[attempt.pk, 1])
    assert client.post(reverse("take", args=[attempt.pk, 1]), {"choice": question.choices.first().pk}).status_code == 302
    client.force_login(teacher)
    assert client.get(reverse("teacher")).context["summary"]["attempts"] == 1
    assert post_current(client, edit, draft, {"action": "restore"}).status_code == 302
    draft.refresh_from_db()
    assert not draft.is_archived and not draft.is_published
    assert_locked()
    assert draft.attempts.get().result.scores["tech"] == 1


def test_last_removal_and_invalid_publish_preserve_draft(client, draft, item):
    url = reverse("bank")
    selected = {"questions": [item.selection_key], "title": " "}
    assert client.post(url, selected).context["form"].errors
    assert client.post(url + "?archive=1", selected).status_code == 403
    assert client.post(reverse("bank_status", args=[item.pk]), {"action": "other"}).status_code == 400
    edit = reverse("edit_test", args=[draft.pk])
    response = post_current(client, edit, draft, {"action": "publish", "title": ""})
    assert response.context["form"].errors
    remove = reverse("remove_question", args=[draft.pk, draft.questions.get().pk])
    assert post_current(client, remove, draft).status_code == 302
    assert not draft.questions.exists()
    page = post_current(client, edit, draft, {"action": "publish", "title": "Новое имя"})
    assert page.context["form"]["title"].value() == "Новое имя"
    draft.refresh_from_db()
    assert not draft.is_published


def test_second_tab_cannot_overwrite_or_delete_an_edited_question(client, draft):
    q = draft.questions.get()
    old = draft.revision
    url = reverse("edit_question", args=[draft.pk, q.pk])
    first = {**question_data("Первая редакция"), "revision": old}
    assert client.post(url, first).status_code == 302
    second = {**question_data("Правка другой вкладки"), "revision": old, "key1": "people"}
    conflict = client.post(url, second)
    assert conflict.status_code == 409
    for value in ("Первая редакция", "Правка другой вкладки", "Технологии", "Работа с людьми"):
        assert value in conflict.content.decode()
    assert client.post(url, question_data("Старая форма")).status_code == 409
    remove = reverse("remove_question", args=[draft.pk, q.pk])
    assert client.post(remove, {"revision": old}).status_code == 409
    assert client.post(reverse("edit_test", args=[draft.pk]), {
        "revision": old, "title": "Не публиковать", "action": "publish",
    }).status_code == 409
    draft.refresh_from_db()
    assert not draft.is_published and draft.revision == old + 1
    assert draft.questions.get().prompt == first["prompt"]
    assert q.choices.first().weights == {"tech": 1}
    assert post_current(client, url, draft, question_data("Сверено")).status_code == 302


def test_changed_shared_weights_cancel_whole_import_until_review(client, teacher, item):
    edit = reverse("bank_edit", args=[item.pk])
    data = {**question_data(), "is_shared": "on"}
    assert post_current(client, edit, item, data).status_code == 302
    item.refresh_from_db()
    old_key = item.selection_key
    old_revision = item.revision
    other = account(40)
    draft = Assessment.objects.create(created_by=other, title="Пустой")
    client.force_login(other)
    bank = reverse("bank")
    assert old_key in client.get(bank).content.decode()
    client.post(reverse("bank_create"), question_data("Второй"))
    own = other.bank_questions.get()
    client.force_login(teacher)
    assert post_current(client, edit, item, {**data, "key1": "people"}).status_code == 302
    assert client.post(edit, {**data, "revision": old_revision}).status_code == 409
    assert client.post(reverse("bank_status", args=[item.pk]), {
        "action": "archive", "revision": old_revision,
    }).status_code == 409
    client.force_login(other)
    selected = {"title": "Сохранить заголовок", "questions": [own.selection_key, old_key]}
    page = client.post(bank, selected)
    assert page.status_code == 409
    assert selected["title"] in page.content.decode()
    assert other.authored_tests.count() == 1
    url = reverse("add_from_bank", args=[draft.pk])
    assert post_current(client, url, draft, selected).status_code == 409
    assert not draft.questions.exists()
    item.refresh_from_db()
    assert not item.is_archived
    selected["questions"] = [own.selection_key, item.selection_key]
    assert post_current(client, url, draft, selected).status_code == 302
    assert draft.questions.count() == 2
    assert draft.questions.get(prompt=item.prompt).choices.first().weights == {"people": 1}


def test_old_draft_page_cannot_change_order_or_title_after_import(client, draft, teacher):
    old_revision = draft.revision
    client.post(reverse("bank_create"), question_data("Ещё один"))
    item = teacher.bank_questions.get(prompt="Ещё один")
    url = reverse("add_from_bank", args=[draft.pk])
    assert post_current(client, url, draft, {"questions": [item.selection_key]}).status_code == 302
    order = list(draft.questions.values_list("pk", flat=True))
    change = {"revision": old_revision, "title": "Подмена", "order": order[::-1]}
    assert client.post(reverse("edit_test", args=[draft.pk]), change).status_code == 409
    assert client.post(url, {**change, "questions": [item.selection_key]}).status_code == 409
    draft.refresh_from_db()
    assert draft.title == "Тест"
    assert list(draft.questions.values_list("pk", flat=True)) == order


def test_bank_edit_after_archive_preserves_original_and_points_to_archive(client, item):
    original = item.prompt
    edit = reverse("bank_edit", args=[item.pk])
    status = reverse("bank_status", args=[item.pk])
    stale = {**question_data("Новая редакция"), "key1": "people", "revision": item.revision}
    assert post_current(client, status, item, {"action": "archive"}).status_code == 302
    page = client.post(edit, stale)
    assert page.status_code == 409
    assert page.context["review_url"] == reverse("bank") + "?archive=1"
    item.refresh_from_db()
    assert item.is_archived and item.prompt == original
    assert item.choices.first().weights == {"tech": 1}


def test_bank_pages_search_all_accessible_questions_and_preserve_selection(client, teacher, item, draft):
    url = reverse("bank")
    BankQuestion.objects.bulk_create([
        BankQuestion(created_by=teacher, prompt=f"Свой {i}") for i in range(BANK_PAGE_SIZE - 1)
    ])
    assert not client.get(url).context["server_search"]
    colleague = account(46)
    client.force_login(colleague)
    client.post(reverse("bank_create"), {**question_data("Участие в походе"), "is_shared": "on"})
    shared = colleague.bank_questions.get()
    private = BankQuestion.objects.create(created_by=colleague, prompt="Закрытый", topic=item.topic)
    client.force_login(teacher)
    page = client.get(url)
    assert len(page.context["items"]) == BANK_PAGE_SIZE
    assert page.context["page"].paginator.count == BANK_PAGE_SIZE + 1
    assert item not in page.context["items"]
    empty = client.post(url, {"browse": 2})
    assert list(empty.context["items"]) == [item]
    assert not empty.context["form"].errors
    assert "Выберите хотя бы один вопрос" not in empty.content.decode()
    data = {"questions": [shared.selection_key], "title": "Мой черновик"}
    page = client.post(url, {**data, "browse": 2})
    assert list(page.context["items"]) == [item]
    assert page.context["other_pages"] == [shared.selection_key]
    assert page.context["form"]["title"].value() == data["title"]
    assert teacher.authored_tests.count() == 1
    filtered = client.post(url, {**data, "browse": 1, "scope": "mine", "q": "  эКсПеДиЦиЯ  "})
    assert list(filtered.context["items"]) == [item]
    assert private.prompt not in filtered.content.decode()
    assert list(client.get(url, {"scope": "shared", "q": "ПОХОДЕ"}).context["items"]) == [shared]
    assert not client.get(url, {"q": "несуществующее"}).context["items"]
    picked = client.post(url, {**data, "browse": 1, "scope": "selected"})
    assert list(picked.context["items"]) == [shared]
    assert not picked.context["other_pages"]
    assert client.post(url, {"browse": 2, "questions": ["a"]}).status_code == 400
    assert client.post(url, {"browse": 2, "questions": [private.selection_key]}).status_code == 409
    data["questions"].append(item.selection_key)
    add = reverse("add_from_bank", args=[draft.pk])
    assert post_current(client, add, draft, {**data, "browse": 2}).status_code == 200
    assert draft.questions.count() == 1
    assert post_current(client, add, draft, {**data, "q": "Что интереснее"}).status_code == 302
    assert list(draft.questions.values_list("prompt", flat=True)) == [item.prompt, shared.prompt]


def test_bank_conflict_on_another_page_shows_current_options_and_keeps_valid_keys(client, teacher, item):
    url = reverse("bank")
    data = {"title": "Выбор", "questions": [item.selection_key], "q": "Новый"}
    BankQuestion.objects.bulk_create([
        BankQuestion(created_by=teacher, prompt=f"Пример {i}") for i in range(BANK_PAGE_SIZE)
    ])
    client.post(reverse("bank_create"), question_data("Новый"))
    new = teacher.bank_questions.get(prompt="Новый")
    data["questions"].append(new.selection_key)
    edit = reverse("bank_edit", args=[item.pk])
    post_current(client, edit, item, {**question_data("Исправлено"), "key1": "design"})
    page = client.post(url, data)
    assert page.status_code == 409
    assert not teacher.authored_tests.exists()
    assert page.context["selected"] == {new.selection_key}
    assert page.context["page"].number == 2
    assert page.context["other_pages"] == [new.selection_key]
    updated = list(page.context["items"])[-1]
    assert updated.changed and updated.prompt == "Исправлено"
    assert updated.choices.all()[0].direction_label == "Творчество"
    assert page.context["form"]["title"].value() == data["title"]
    assert page.context["query"] == ""


def test_bank_archive_paginates_only_own_archived_questions(client, teacher, item):
    url = reverse("bank")
    original = BankQuestion.objects.create(created_by=teacher, prompt="Архивный", is_archived=True)
    BankQuestion.objects.bulk_create([
        BankQuestion(created_by=teacher, prompt=f"Пример {i}", is_archived=True) for i in range(BANK_PAGE_SIZE)
    ])
    page = client.get(url, {"archive": "1", "browse": "2"})
    assert list(page.context["items"]) == [original]
    assert "Создать черновик" not in page.content.decode()
    assert list(client.get(url, {"archive": "1", "q": "архив"}).context["items"]) == [original]
    assert not client.get(url, {"q": "архив"}).context["items"]


def test_archive_and_restore_repeated_or_from_stale_page(client, draft):
    edit = reverse("edit_test", args=[draft.pk])
    for action, archived in (("archive", True), ("restore", False)):
        old = draft.revision
        assert post_current(client, edit, draft, {"action": action}).status_code == 302
        assert client.post(edit, {"action": "publish", "revision": old}).status_code == 409
        assert post_current(client, edit, draft, {"action": action}).status_code == 302
        draft.refresh_from_db()
        assert draft.revision == old + 1
        assert draft.is_archived is archived and not draft.is_published


def test_blank_prompt_in_existing_data_blocks_publication_and_import(client, item, draft):
    draft.questions.update(prompt="   ")
    page = post_current(client, reverse("edit_test", args=[draft.pk]), draft,
                        {"action": "publish", "title": draft.title})
    assert "Укажите текст вопроса" in page.content.decode()
    draft.refresh_from_db()
    assert not draft.is_published
    item.prompt = "   "
    item.save()
    page = client.post(reverse("bank"), {"title": "Новый", "questions": [item.selection_key]})
    assert page.status_code == 409
    assert Assessment.objects.count() == 1


def test_publication_in_another_tab_allows_review_but_blocks_stale_edit(client, draft):
    old = draft.revision
    edit = reverse("edit_test", args=[draft.pk])
    q = draft.questions.get()
    assert client.post(edit, {"revision": old, "action": "publish"}).status_code == 302
    stale = {"revision": old, **question_data("Не менять")}
    response = client.post(reverse("edit_question", args=[draft.pk, q.pk]), stale)
    assert response.status_code == 409
    assert response.context["review_url"] == edit
    assert client.post(reverse("remove_question", args=[draft.pk, q.pk]), stale).status_code == 409
    assert client.post(edit, {"revision": old, "title": "Другое"}).status_code == 409
    assert draft.questions.get().prompt == q.prompt
    draft.refresh_from_db()
    assert draft.is_published and draft.title == "Тест"


@pytest.mark.django_db(transaction=True)
def test_simultaneous_edits_preserve_exactly_one_whole_form(client, draft):
    q = draft.questions.get()
    url = reverse("edit_question", args=[draft.pk, q.pk])
    barrier = Barrier(2)

    def submit(label):
        try:
            tab = Client()
            tab.cookies.update(client.cookies)
            data = {**question_data(label), "text1": label, "revision": draft.revision}
            barrier.wait(timeout=10)
            return tab.post(url, data).status_code, label
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = dict(pool.map(submit, ("Редакция А", "Редакция Б")))
    assert set(results) == {302, 409}
    q.refresh_from_db()
    assert q.prompt == q.choices.first().text == results[302]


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
