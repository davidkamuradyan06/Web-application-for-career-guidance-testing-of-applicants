"""Opt-in, loopback-only HTTP experiment against Django's disposable test database."""

import csv
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from pathlib import Path
from time import perf_counter
from urllib.parse import urlencode

from django.conf import settings
from django.test import Client, LiveServerTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile, User
from assessments.models import Attempt, Test as Assessment
from awards.models import Award

DIRECTIONS = ("tech", "science", "design", "people")
# Each level occurs once at every position. The first batch warms up all four workers.
ROUNDS = ((4,), (1, 2, 4), (2, 4, 1), (4, 1, 2))
STEPS = ("dashboard", "start", "q1", "a1", "q2", "a2", "q3", "a3", "q4", "finish", "result", "pdf")


def prepare_student(number):
    user = User.objects.create_user(f"+120255501{number:02d}", phone_verified_at=timezone.now())
    Profile.objects.create(user=user, first_name="Ученик", last_name=f"Пример {number}")
    client = Client()
    client.force_login(user)
    session = client.cookies[settings.SESSION_COOKIE_NAME].value
    return user.pk, session


def visit(port, test_id, session, choices, row):
    # The caller supplies only a port from LiveServerTestCase. No remote load targets.
    http = HTTPConnection("127.0.0.1", port, timeout=15)
    cookies = SimpleCookie()
    cookies[settings.SESSION_COOKIE_NAME] = session

    def request(step, path, data=None):
        headers = {"Cookie": "; ".join(f"{key}={item.coded_value}" for key, item in cookies.items())}
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            headers["X-CSRFToken"] = cookies[settings.CSRF_COOKIE_NAME].value
        start = perf_counter()
        http.request("GET" if data is None else "POST", path,
                     None if data is None else urlencode(data), headers)
        response = http.getresponse()
        content = response.read()
        row[step] = round((perf_counter() - start) * 1000, 3)
        row["requests"] += 1
        if response.status != (200 if data is None else 302):
            raise AssertionError(f"{step} HTTP {response.status}")
        for key, value in response.getheaders():
            if key.lower() == "set-cookie":
                cookies.load(value)
        return content if data is None else response.getheader("Location")

    start = perf_counter()
    try:
        request("dashboard", "/student/")
        path = request("start", f"/tests/{test_id}/start/", {})
        for index, choice in enumerate(choices, 1):
            page = request(f"q{index}", path)
            if f'name="choice" value="{choice}"'.encode() not in page:
                raise AssertionError(f"Unexpected question {index}")
            path = request(f"a{index}" if index < 4 else "finish", path, {"choice": choice})
        result = request("result", path)
        link = re.search(rb'href="(/awards/[0-9a-f-]+/)"', result)
        if not link:
            raise AssertionError("Certificate link missing")
        pdf = request("pdf", link[1].decode("ascii"))
        if not (pdf.startswith(b"%PDF") and pdf.rstrip().endswith(b"%%EOF")):
            raise AssertionError("Invalid PDF response")
        row["flow_ms"] = round((perf_counter() - start) * 1000, 3)
        return path, link[1].decode("ascii"), pdf
    finally:
        http.close()


@override_settings(DEBUG=False, SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False, SMS_BACKEND="disabled")
class LocalLoadChecks(LiveServerTestCase):
    host = "127.0.0.1"

    def test_student_workload(self):
        teacher = User.objects.create_user("+12025550199", role=User.Role.TEACHER,
                                           phone_verified_at=timezone.now())
        exam = Assessment.objects.create(created_by=teacher, title="Проверка", is_published=True)
        options = []
        for i in range(1, 5):
            question = exam.questions.create(position=i, prompt=f"Вопрос {i}")
            options.append([
                question.choices.create(position=j, text=f"Ответ {j}", weights={key: 1}).pk
                for j, key in enumerate(DIRECTIONS, 1)
            ])

        directory = Path(settings.BASE_DIR) / "artifacts" / "qa"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"load-{datetime.now():%Y%m%d-%H%M%S-%f}.csv"
        print(f"Local HTTP results (ms): {path.name}", flush=True)
        with path.open("x", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=[
                "round", "workers", "sample", "status", "requests", "batch_ms", "flow_ms", *STEPS,
            ])
            writer.writeheader()
            number = 0
            for cycle, levels in enumerate(ROUNDS):
                for workers in levels:
                    size = 8 if cycle else 4
                    students = [prepare_student(number + i) for i in range(size)]
                    number += size
                    rows = [dict(round=cycle, workers=workers, sample=i + 1, status="failed", requests=0)
                            for i in range(size)]
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        before = perf_counter()
                        futures = []
                        for i, (_, session) in enumerate(students):
                            choices = [answers[i % 4] for answers in options]
                            futures.append(pool.submit(visit, self.server_thread.port, exam.pk,
                                                       session, choices, rows[i]))
                    elapsed = round((perf_counter() - before) * 1000, 3)
                    # Check persisted records outside the timed interval. Log every flow in this batch.
                    failures = []
                    for i, ((student_id, _), future) in enumerate(zip(students, futures, strict=True)):
                        try:
                            result_url, link, pdf = future.result()
                            attempt = Attempt.objects.get(student_id=student_id, test=exam)
                            self.assertIsNotNone(attempt.submitted_at)
                            self.assertCountEqual(attempt.answers.values_list("choice_id", flat=True),
                                                  [answers[i % 4] for answers in options])
                            self.assertEqual(result_url, reverse("result", args=[attempt.result.pk]))
                            self.assertEqual(attempt.result.scores, {
                                key: 4 if j == i % 4 else 0 for j, key in enumerate(DIRECTIONS)
                            })
                            award = Award.objects.get(result=attempt.result, kind=Award.Kind.CERTIFICATE)
                            self.assertEqual(link, reverse("download", args=[award.serial]))
                            if bytes(award.pdf) != pdf:
                                self.fail("PDF does not match the stored certificate")
                            self.assertEqual(rows[i]["requests"], len(STEPS))
                            rows[i]["status"] = "ok"
                        except Exception as exc:
                            failures.append(exc)
                        writer.writerow({**rows[i], "batch_ms": elapsed})
                    output.flush()
                    print(f"round={cycle} workers={workers} flows={size} failed={len(failures)} ms={elapsed}",
                          flush=True)
                    if failures:
                        raise failures[0]
            self.assertEqual(Attempt.objects.count(), number)
            self.assertEqual(Award.objects.count(), number)
