"""Opt-in measurement of page generation with growing synthetic teacher data."""

import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
from time import perf_counter

import pytest
from django.conf import settings
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile, User
from assessments.models import (
    Answer, Attempt, BankChoice, BankQuestion, Choice, Question, Result, Test as Assessment,
)
from assessments.services import DIRECTIONS


def add_tests(author, pupils, start, stop):
    tests = Assessment.objects.bulk_create([
        Assessment(created_by=author, title=f"Тест {i:03}", is_published=True) for i in range(start, stop)
    ])
    bank = BankQuestion.objects.bulk_create([
        BankQuestion(created_by=author, prompt=f"Какое занятие выбрать в ситуации {i:04}?", topic="Практика")
        for i in range(start * 5, stop * 5)
    ])
    questions = Question.objects.bulk_create([
        Question(test=tests[i // 5], position=i % 5 + 1, prompt=q.prompt) for i, q in enumerate(bank)
    ])
    for model, sources in ((BankChoice, bank), (Choice, questions)):
        model.objects.bulk_create([
            model(question=q, text=f"Занятие {i}", position=i, weights={key: 1})
            for q in sources for i, key in enumerate(DIRECTIONS, 1)
        ])
    now = timezone.now()
    attempts = Attempt.objects.bulk_create([
        Attempt(test=test, student=pupil, started_at=now, submitted_at=now)
        for test in tests for pupil in pupils
    ])
    first_choices = defaultdict(list)
    for test_id, question_id, choice_id in Choice.objects.filter(
        question__test__in=tests, position=1
    ).values_list("question__test_id", "question_id", "pk"):
        first_choices[test_id].append((question_id, choice_id))
    Answer.objects.bulk_create([
        Answer(attempt=a, question_id=q, choice_id=c)
        for a in attempts for q, c in first_choices[a.test_id]
    ])
    Result.objects.bulk_create([Result(attempt=a, scores={"tech": 5}, calculated_at=now) for a in attempts])


@pytest.mark.django_db
def test_teacher_volume(client):
    teacher = User.objects.create_user("+12025550199", role=User.Role.TEACHER, phone_verified_at=timezone.now())
    pupils = [User.objects.create_user(f"+120255501{i:02}", phone_verified_at=timezone.now()) for i in range(10)]
    for i, pupil in enumerate(pupils):
        Profile.objects.create(user=pupil, first_name="Ученик", last_name=f"Пример {i}")
    client.force_login(teacher)
    directory = Path(settings.BASE_DIR) / "artifacts" / "qa"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"volume-{datetime.now():%Y%m%d-%H%M%S-%f}.csv"
    print(f"Results: {path.name}")
    counts = {}
    with path.open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["tests", "questions", "results", "page", "queries", "html_bytes",
                         "run1_ms", "run2_ms", "run3_ms", "run4_ms", "run5_ms"])
        previous = 0
        for total in (3, 30, 120):
            add_tests(teacher, pupils, previous, total)
            previous = total
            assert BankQuestion.objects.count() == total * 5
            assert Answer.objects.count() == total * 50
            for name in ("bank", "teacher"):
                url = reverse(name)
                # Count queries during the warm-up only. Timings exclude SQL logging.
                with CaptureQueriesContext(connection) as queries:
                    response = client.get(url)
                assert response.status_code == 200
                query_count = len(queries)
                assert 0 < query_count == counts.setdefault(name, query_count)
                if name == "teacher":
                    summary = response.context["summary"]
                    assert summary["attempts"] == total * 10 and summary["students"] == 10
                    assert summary["total"] == total * 50
                    assert len(response.context["results"]) == 10
                else:
                    assert response.context["items"][0].prompt.endswith(f"{total * 5 - 1:04}?")
                size = len(response.content)
                times = []
                for _ in range(5):
                    start = perf_counter()
                    page = client.get(url)
                    times.append(round((perf_counter() - start) * 1000, 3))
                    assert page.status_code == 200 and len(page.content) == size
                writer.writerow([total, total * 5, total * 10, name, query_count, size, *times])
                print(f"{name} tests={total} sql={query_count} bytes={size} median_ms={median(times)}")
