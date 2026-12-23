from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.core.exceptions import ValidationError
from django.db import connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile, User
from assessments.models import Answer, Attempt, Result, Test as Assessment
from awards.models import Award
from awards.services import issue_document


@pytest.fixture
def teacher(db):
    return User.objects.create_user(
        "+12025550166", role=User.Role.TEACHER, phone_verified_at=timezone.now()
    )


@pytest.fixture
def student(db):
    user = User.objects.create_user("+12025550167", phone_verified_at=timezone.now())
    Profile.objects.create(user=user, first_name="Иван", last_name="Тестов")
    return user


@pytest.fixture
def published(teacher):
    client = Client()
    client.force_login(teacher)
    created = client.post(reverse("create_test"), {"title": "Проверка интересов"})
    test = Assessment.objects.get(created_by=teacher)
    assert created.url == reverse("edit_test", args=[test.pk])
    url = reverse("add_question", args=[test.pk])
    data = {}
    for number, direction in enumerate(("tech", "science", "design", "people"), 1):
        data[f"text{number}"] = f"Вариант {number}"
        data[f"key{number}"] = direction
    for prompt in ("Первый вопрос", "Второй вопрос"):
        response = client.post(url, dict(data, prompt=prompt, revision=test.revision))
        test.refresh_from_db()
        assert response.url == created.url
    client.post(created.url, {"action": "publish", "revision": test.revision})
    test.refresh_from_db()
    assert test.is_published
    return test


def test_repeated_option_text_is_rejected(client, teacher):
    draft = Assessment.objects.create(title="Черновик", created_by=teacher)
    client.force_login(teacher)
    data = {"prompt": "Как провести вечер?", "revision": draft.revision}
    for number, text in enumerate(("Собрать робота", "Читать", "Рисовать", " ЧИТАТЬ "), 1):
        data[f"text{number}"] = text
        data[f"key{number}"] = "design"
    response = client.post(reverse("add_question", args=[draft.pk]), data)
    assert "Укажите четыре разных варианта" in response.content.decode()
    assert not draft.questions.exists()


@pytest.mark.django_db(transaction=True)
def test_result_certificate_and_teacher_scope(client, published, student):
    client.force_login(student)
    first, last = published.questions.all()
    start = client.post(reverse("start", args=[published.pk]))
    step = client.post(start.url, {"choice": first.choices.get(position=3).pk})
    page = client.post(step.url, {"choice": last.choices.get(position=3).pk}, follow=True)
    item = Result.objects.get()
    assert item.scores == {"tech": 0, "design": 2, "science": 0, "people": 0}
    assert [row["label"] for row in page.context["leaders"]] == ["Творчество"]
    certificate = Award.objects.get(result=item)
    assert certificate.recipient_name == "Тестов Иван"
    url = reverse("download", args=[certificate.serial])
    download = client.get(url)
    assert download.status_code == 200
    assert download["Content-Type"] == "application/pdf"
    assert download.content.startswith(b"%PDF")
    assert download.content == bytes(certificate.pdf)
    with pytest.raises(ValueError):
        issue_document(item, Award.Kind.DIPLOMA)
    assert Award.objects.count() == 1

    details = reverse("result", args=[item.pk])
    assert "no-store" in client.get(details)["Cache-Control"]
    assert "no-store" in client.get(reverse("student"))["Cache-Control"]
    client.force_login(User.objects.create_superuser("+12025550160"))
    assert client.get(details).status_code == 403
    client.force_login(published.created_by)
    assert item in client.get(reverse("teacher")).context["results"]
    assert client.get(details).status_code == 200
    assert client.get(url).status_code == 403
    client.force_login(User.objects.create_user(
        "+12025550168", role=User.Role.TEACHER, phone_verified_at=timezone.now()
    ))
    assert item not in client.get(reverse("teacher")).context["results"]
    assert client.get(details).status_code == 404
    assert client.get(reverse("edit_test", args=[published.pk])).status_code == 404


@pytest.mark.django_db(transaction=True)
def test_parallel_start_and_final_answer_from_same_session(client, published, student):
    client.force_login(student)
    first, last = published.questions.all()

    def double_post(url, data):
        barrier = Barrier(2)

        def send():
            try:
                tab = Client()
                tab.cookies.update(client.cookies)
                barrier.wait(timeout=10)
                response = tab.post(url, data)
                assert response.status_code == 302
                return response.url
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(send) for _ in range(2)]
            return [request.result() for request in requests]

    starts = double_post(reverse("start", args=[published.pk]), {})
    attempt = Attempt.objects.get(student=student, test=published)
    assert starts == [reverse("take", args=[attempt.pk, first.position])] * 2
    second = client.post(starts[0], {"choice": first.choices.get(position=1).pk})
    results = double_post(second.url, {"choice": last.choices.get(position=2).pk})
    result = Result.objects.get(attempt=attempt)
    assert results == [reverse("result", args=[result.pk])] * 2
    assert result.scores == {"tech": 1, "science": 1, "design": 0, "people": 0}
    assert attempt.answers.count() == 2
    assert Award.objects.filter(result=result, kind=Award.Kind.CERTIFICATE).count() == 1


def test_blank_or_unrelated_answer_and_skipped_question(client, published, student):
    first, last = published.questions.all()
    client.force_login(student)
    start = client.post(reverse("start", args=[published.pk]))
    attempt = Attempt.objects.get()
    second_choice = last.choices.first()
    for payload in ({}, {"choice": second_choice.pk}):
        response = client.post(start.url, payload)
        assert "Выбери один из вариантов ответа" in response.content.decode()
        assert not attempt.answers.exists()
    last_url = reverse("take", args=[attempt.pk, last.position])
    skipped = client.post(last_url, {"choice": second_choice.pk})
    assert skipped.url == start.url
    assert attempt.answers.count() == 1
    assert not Result.objects.exists()
    assert not Award.objects.exists()


def test_student_cannot_continue_or_change_another_students_attempt(client, published, student):
    client.force_login(student)
    first = client.post(reverse("start", args=[published.pk])).url
    original = published.questions.first().choices.first()
    last = client.post(first, {"choice": original.pk}).url
    other = User.objects.create_user("+12025550170", phone_verified_at=timezone.now())
    client.force_login(other)
    for url, question in zip((first, last), published.questions.all(), strict=True):
        assert client.get(url).status_code == 404
        assert client.post(url, {"choice": question.choices.last().pk}).status_code == 404
    assert Answer.objects.get().choice == original
    assert Attempt.objects.get().submitted_at is None
    assert not Result.objects.exists() and not Award.objects.exists()


def test_answer_model_checks_links(published, student):
    first, last = published.questions.all()
    attempt = Attempt.objects.create(student=student, test=published)
    answer = Answer(attempt=attempt, question=first, choice=first.choices.first())
    answer.full_clean()
    with pytest.raises(ValidationError) as missing:
        Answer().full_clean()
    assert set(missing.value.message_dict) == {"attempt", "question", "choice"}
    answer = Answer(attempt=attempt, question=first, choice=last.choices.first())
    with pytest.raises(ValidationError) as error:
        answer.full_clean()
    assert "choice" in error.value.message_dict
    another = Assessment.objects.create(title="Другой тест", created_by=published.created_by)
    attempt.test = another
    answer.choice = first.choices.first()
    with pytest.raises(ValidationError) as error:
        answer.full_clean()
    assert "question" in error.value.message_dict


def test_newer_student_answer_survives_stale_tab_and_can_be_revised(client, student, published):
    client.force_login(student)
    url = client.post(reverse("start", args=[published.pk])).url
    first, second, third, _ = published.questions.first().choices.all()
    assert client.post(url, {"choice": first.pk, "seen_choice": ""}).status_code == 302
    # A second tab was opened before the first answer, or shows an even older value.
    for seen in ("", str(third.pk)):
        page = client.post(url, {"choice": second.pk, "seen_choice": seen})
        assert page.status_code == 409
        assert page.context["selected"] == first.pk
        assert Answer.objects.get().choice == first
    assert client.post(url, {"choice": first.pk, "seen_choice": ""}).status_code == 302
    assert client.post(url, {"choice": second.pk, "seen_choice": first.pk}).status_code == 302
    assert Answer.objects.get().choice == second


@pytest.mark.parametrize("damage", ["wrong_choice", "extra_answer"])
def test_inconsistent_answers_do_not_produce_scores(client, student, published, damage):
    client.force_login(student)
    first, last = published.questions.all()
    start = client.post(reverse("start", args=[published.pk]))
    step = client.post(start.url, {"choice": first.choices.first().pk})
    attempt = Attempt.objects.get()
    # Simulate records imported outside the form. The teacher's test itself is valid.
    if damage == "wrong_choice":
        attempt.answers.update(choice=last.choices.first())
    else:
        other = Assessment.objects.create(title="Другой тест", created_by=published.created_by)
        question = other.questions.create(position=1, prompt="Другой вопрос")
        choice = question.choices.create(position=1, text="Вариант", weights={"design": 1})
        attempt.answers.create(question=question, choice=choice)
    page = client.post(step.url, {"choice": last.choices.last().pk}, follow=True)
    assert not Result.objects.exists() and not Award.objects.exists()
    assert "Ответы сохранены" in page.content.decode()
    attempt.refresh_from_db()
    assert attempt.submitted_at is None
    assert attempt.answers.get(question=last).choice == last.choices.last()


@pytest.mark.parametrize("submitted", [True, False])
def test_inconsistent_completion_state_is_read_only(client, student, published, submitted):
    client.force_login(student)
    attempt = Attempt.objects.create(student=student, test=published, submitted_at=timezone.now() if submitted else None)
    if not submitted:
        Result.objects.create(attempt=attempt, scores={"science": 2})
    first = published.questions.first()
    url = reverse("take", args=[attempt.pk, first.position])
    for response in (client.get(url), client.post(url, {"choice": first.choices.first().pk})):
        assert response.status_code == 409
        assert "преподавател" in response.content.decode()
    assert not attempt.answers.exists() and not Award.objects.exists()
    assert Result.objects.count() == (0 if submitted else 1)


def test_demo_and_ordinary_catalogs_do_not_mix(client, published, student, settings):
    settings.DEBUG = True
    demo = User.objects.create_user(
        "+12025550169", role=User.Role.TEACHER, phone_verified_at=timezone.now(), is_demo=True
    )
    demo_test = Assessment.objects.create(title="Демо", created_by=demo, is_published=True)
    question = demo_test.questions.create(position=1, prompt="Пример")
    for number, direction in enumerate(("tech", "science", "design", "people"), 1):
        question.choices.create(text=str(number), position=number, weights={direction: 1})
    anonymous = client.get(reverse("home"))
    assert list(anonymous.context["tests"]) == [demo_test]
    client.force_login(student)
    page = client.get(reverse("home"))
    assert published in page.context["tests"]
    assert demo_test not in page.context["tests"]
    assert client.post(reverse("start", args=[demo_test.pk])).status_code == 404
    assert not Attempt.objects.exists()


@pytest.mark.parametrize("demo_owner, demo_author, complete", [
    (True, False, True), (False, True, True), (False, False, False),
])
def test_history_rejects_cross_mode_or_unfinished_records(client, settings, student, demo_owner, demo_author, complete):
    settings.DEBUG = True
    student.is_demo = demo_owner
    student.save()
    author = User.objects.create_user("+12025550168", role=User.Role.TEACHER, is_demo=demo_author)
    test = Assessment.objects.create(created_by=author, title="Некорректная история")
    attempt = Attempt.objects.create(student=student, test=test, submitted_at=timezone.now() if complete else None)
    item = Result.objects.create(attempt=attempt, scores={"tech": 1})
    award = Award.objects.create(result=item, kind=Award.Kind.CERTIFICATE, recipient_name="Пример",
                                 issued_at=timezone.now(), pdf=b"existing document")
    client.force_login(student)
    page = client.get(reverse("student"))
    assert not page.context["results"] and not page.context["awards"]
    assert client.get(reverse("result", args=[item.pk])).status_code == 404
    assert client.post(reverse("retry_certificate", args=[item.pk])).status_code == 404
    assert client.get(reverse("download", args=[award.serial])).status_code == 404
    assert bytes(Award.objects.get().pdf) == b"existing document"


def test_published_questions_are_locked_even_for_the_author(client, published):
    client.force_login(published.created_by)
    question = published.questions.first()
    url = reverse("edit_question", args=[published.pk, question.pk])
    assert client.get(url).status_code == 403
    assert client.post(url, {"prompt": "Замена"}).status_code == 403
    question.refresh_from_db()
    assert question.prompt == "Первый вопрос"


def test_changed_weights_during_attempt_keep_answers_without_a_result(client, published, student):
    first, last = published.questions.all()
    client.force_login(student)
    start = client.post(reverse("start", args=[published.pk]))
    step = client.post(start.url, {"choice": first.choices.first().pk})
    # Simulate an inconsistent import outside the teacher's editor.
    first.choices.update(weights={})
    page = client.post(step.url, {"choice": last.choices.first().pk}, follow=True)
    assert "Ответы сохранены" in page.content.decode()
    assert Attempt.objects.get().submitted_at is None
    assert Answer.objects.count() == 2
    assert not Result.objects.exists()
    assert not Award.objects.exists()
