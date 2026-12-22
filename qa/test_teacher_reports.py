from datetime import datetime, timezone
from io import BytesIO

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import load_workbook

from accounts.models import Profile, User
from assessments.models import Attempt, Result, Test as Assessment


def user(suffix, role=User.Role.STUDENT, demo=False):
    return User.objects.create_user(
        f"+120255501{suffix}", role=role, is_demo=demo,
        phone_verified_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def record(test, student, day, scores, hour=0):
    when = datetime(2026, 12, day, hour, 59, tzinfo=timezone.utc)
    attempt = Attempt.objects.create(student=student, test=test, started_at=when, submitted_at=when)
    return Result.objects.create(attempt=attempt, calculated_at=when, scores=scores)


@pytest.fixture
def report(db, client):
    teacher = user(41, User.Role.TEACHER)
    client.force_login(teacher)
    test = Assessment.objects.create(created_by=teacher, title="=2+2")
    other = Assessment.objects.create(created_by=teacher, title="Второй тест")
    student = user(42)
    Profile.objects.create(user=student, first_name="Имя", last_name="=Фамилия")
    record(test, student, 11, {"tech": 2, "design": 2})
    record(test, student, 12, {"science": 1}, hour=23)
    record(other, user(43), 13, {"people": 1})
    outsider = Assessment.objects.create(created_by=user(44, User.Role.TEACHER), title="Чужой тест")
    record(outsider, student, 12, {"tech": 100})
    record(test, user(45, demo=True), 12, {"design": 100})
    return test, student, outsider


def read_sheet(response):
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    assert response["Content-Disposition"].endswith('filename="proftest-results.xlsx"')
    data = b"".join(response.streaming_content)
    return load_workbook(BytesIO(data)).active


@pytest.mark.django_db
def test_report_query_count_does_not_grow_per_visible_student(client):
    teacher = user(70, User.Role.TEACHER)
    client.force_login(teacher)
    exam = Assessment.objects.create(created_by=teacher, title="Сравнение")
    counts = []
    for i in range(1, 11):
        pupil = user(70 + i)
        Profile.objects.create(user=pupil, first_name="Ученик", last_name=f"Пример {i}")
        record(exam, pupil, i, {"tech": 1})
        if i in (1, 10):
            with CaptureQueriesContext(connection) as queries:
                page = client.get(reverse("teacher"))
            assert page.status_code == 200
            assert len(page.context["results"]) == i
            assert page.context["summary"]["students"] == i
            counts.append(len(queries))
            print(f"teacher rows={i} queries={len(queries)} html_bytes={len(page.content)}")
    assert counts[1] == counts[0]


def test_summary_counts_students_once_and_uses_only_owned_results(client, report):
    test, student, _ = report
    page = client.get(reverse("teacher"))
    assert page.status_code == 200
    summary = page.context["summary"]
    assert summary["students"] == 2
    assert summary["attempts"] == 3
    assert summary["total"] == 6
    assert summary["by_test"][0] == (test, 2)
    assert [row["value"] for row in summary["directions"]] == [2, 1, 2, 1]
    assert "Чужой тест" not in page.content.decode()
    assert student.phone not in page.content.decode()
    sheet = read_sheet(client.get(reverse("export_results")))
    assert sheet.max_row == 4
    assert sheet.freeze_panes == "C2"
    assert sheet.auto_filter.ref == "A1:I4"
    assert sheet["B2"].value == "Участник"
    assert sheet["B4"].value == "=Фамилия Имя"
    assert sheet["D4"].value == "=2+2"
    assert sheet["B4"].data_type == sheet["D4"].data_type == "s"
    assert set(sheet["I4"].value.split(", ")) == {"Технологии", "Творчество"}
    assert student.phone not in str(list(sheet.values))


def test_inclusive_dates_and_test_filter_also_apply_to_export(client, report):
    test, _, _ = report
    query = {"test": test.pk, "date_from": "2026-12-12", "date_to": "2026-12-12"}
    page = client.get(reverse("teacher"), query)
    assert page.context["summary"]["attempts"] == 1
    assert page.context["summary"]["total"] == 1
    sheet = read_sheet(client.get(reverse("export_results"), query))
    assert sheet.max_row == 2
    assert sheet["A2"].value == datetime(2026, 12, 12, 23, 59)
    assert list(sheet.values)[1][4:] == (0, 1, 0, 0, "Исследования")


def test_foreign_test_and_invalid_dates_cannot_widen_export(client, report):
    _, _, outsider = report
    for query in ({"test": outsider.pk}, {"test": "bad"}, {"date_from": "2026-02-31"},
                  {"date_from": "2026-12-12", "date_to": "2026-12-11"}):
        page = client.get(reverse("teacher"), query)
        assert page.context["filters"].errors
        assert not page.context["results"]
        assert reverse("export_results") not in page.content.decode()
        assert client.get(reverse("export_results"), query).status_code == 400


def test_no_results_and_unusable_scores(client, report):
    test, student, _ = report
    query = {"date_from": "2026-12-14"}
    page = client.get(reverse("teacher"), query)
    assert page.context["summary"]["attempts"] == 0
    assert "результатов нет" in page.content.decode()
    assert read_sheet(client.get(reverse("export_results"), query)).max_row == 1
    record(test, student, 14, {"tech": -2})
    page = client.get(reverse("teacher"), query)
    assert page.context["summary"]["excluded"] == 1
    assert page.context["summary"]["total"] == 0
    assert "Нет данных" in page.content.decode()
    assert list(read_sheet(client.get(reverse("export_results"), query)).values)[1][4:8] == (None,) * 4


def test_export_includes_every_filtered_page(client, report):
    test, student, _ = report
    for day in range(14, 25):
        record(test, student, day, {"people": 3})
    query = {"test": test.pk, "page": 2}
    page = client.get(reverse("teacher"), query)
    assert len(page.context["results"]) == 3
    assert page.context["summary"]["attempts"] == 13
    assert page.context["summary"]["students"] == 1
    assert read_sheet(client.get(reverse("export_results"), query)).max_row == 14


def test_report_permissions(client, report):
    _, student, _ = report
    url = reverse("export_results")
    assert client.post(url).status_code == 405
    client.force_login(student)
    assert client.get(url).status_code == 403
    assert client.get(reverse("teacher")).status_code == 403
    client.logout()
    assert client.get(url).url.startswith(reverse("login"))
