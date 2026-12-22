"""Isolated browser trials. Use python -m qa.study, never point these at a running site."""

import csv
import os
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from time import perf_counter

import pytest
from django.core.management import call_command
from django.db import connection
from openpyxl import load_workbook
from playwright.sync_api import expect, sync_playwright

from assessments.models import Attempt, BankQuestion, Result, Test as Assessment
from assessments.services import copy_question
from qa.study import CASES, FIELDS, METHODS, schedule

if not os.environ.get("STUDY_CSV"):
    pytest.skip("Запускайте через python -m qa.study", allow_module_level=True)

MODE = os.environ["STUDY_MODE"]
ROUNDS = int(os.environ["STUDY_ROUNDS"])
PANEL = Path(__file__).with_name("study_panel.js").read_text(encoding="utf-8")
REPORT_TITLE = "Профессия по интересам"
DAY = "2026-12-10"


def prepare(case):
    assert connection.vendor == "postgresql"
    assert connection.settings_dict["NAME"] == "test_proftest_study"
    call_command("seed_demo", verbosity=0)
    source = Assessment.objects.get(title=REPORT_TITLE)
    if case == "report":
        result = Result.objects.get(attempt__test=source)
        at = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
        Result.objects.filter(pk=result.pk).update(calculated_at=at)
        return source.pk
    if case == "bank":
        return BankQuestion.objects.order_by("-pk").first().pk
    draft = Assessment.objects.create(title="Проверка", created_by=source.created_by,
                                      is_published=case == "archive")
    first, second = source.questions.all()[:2]
    question = copy_question(first, draft, 1)
    if case == "draft":
        return draft.pk, question.pk
    copy_question(second, draft, 2)
    return draft.pk


class Trial:
    def __init__(self, browser, base, row, setup):
        self.setup = setup
        # A fixed Playwright viewport would ignore the participant resizing Edge.
        self.context = browser.new_context(no_viewport=True, accept_downloads=True)
        self.signed_in = set()
        self.base = base
        self.row = row
        self.human = row["method"] == "manual"
        self.guided = row["method"] != "auto"
        self.timeout = 180000 if self.human else 10000
        self.title = f'ПрофТест · {CASES[row["case"]]} · повтор {row["round"]} из {ROUNDS}'

    def page(self, role, path):
        # Two tabs in a single visible window. The two loopback host names keep
        # the pupil and teacher session cookies separate in the archive case.
        page = self.context.new_page()
        page.set_default_timeout(self.timeout)
        base = self.base if role == "teacher" else self.base.replace("127.0.0.1", "localhost")
        if role not in self.signed_in:
            page.goto(base + "/login/")
            page.locator(f'main form[action="/demo/{role}/"] button').click()
            page.wait_for_url(f"**/{role}/")
            self.signed_in.add(role)
        if page.url != base + path:
            page.goto(base + path)
        page.evaluate("document.fonts.ready")
        return page

    def show(self, page, message, buttons=()):
        page.bring_to_front()
        if not self.guided:
            return
        page.evaluate(PANEL, dict(title=self.title, message=message, buttons=buttons))
        if self.row["method"] == "practice" and len(buttons) == 2:
            folder = Path(os.environ["STUDY_CSV"]).with_suffix("")
            folder.mkdir(exist_ok=True)
            check_resizing(page, folder, self.row["case"])
        if buttons:
            if not self.human:
                page.locator("#study-panel button").first.click()
            wait = 600000 if self.human and len(buttons) == 1 else self.timeout
            page.wait_for_selector("#study-panel[data-answer]", timeout=wait)
            answer = page.locator("#study-panel").get_attribute("data-answer")
            if answer != "0":
                self.row["status"] = "disagreed"
                pytest.fail("Участник отметил расхождение. Сохраните протокол для разбора.")

    def begin(self, page, task):
        self.row["setup_s"] = elapsed(self.setup)
        start = perf_counter()
        try:
            if self.guided:
                self.show(page, task + " Вкладки переключатся сами. Следуйте подсказкам сверху.", ["Начать"])
        finally:
            self.row["intro_s"] = elapsed(start) if self.guided else 0
        self.start = perf_counter()

    def observe(self, page, expected):
        self.row["action_s"] = elapsed(self.start)
        self.check = perf_counter()
        self.show(page, expected, ["Совпало", "Есть расхождение"])

    def bank(self, item_id):
        picker = self.page("teacher", "/teacher/bank/")
        editor = self.page("teacher", f"/teacher/bank/{item_id}/")
        card = picker.locator(".bank-item").first
        self.begin(picker, "Проверьте, заметит ли сайт замену балла в уже выбранном вопросе.")
        self.show(picker, "Отметьте первый вопрос. В поле названия введите «Сборка» без кавычек. Дождитесь смены вкладки.")
        if not self.human:
            card.get_by_role("checkbox").check()
            picker.fill("#id_title", "Сборка")
        expect(card.get_by_role("checkbox")).to_be_checked()
        expect(picker.locator("#id_title")).to_have_value("Сборка")
        self.show(editor, "В поле «Направление 1» выберите «Работа с людьми». Нажмите «Сохранить в банк».")
        if self.row["method"] == "practice":
            check_resizing(editor, Path(os.environ["STUDY_CSV"]).with_suffix(""), "editor")
        if not self.human:
            editor.select_option("#id_key1", "people")
            editor.get_by_role("button", name="Сохранить в банк").click()
        editor.wait_for_url("**/teacher/bank/")
        self.show(picker, "Нажмите «Создать черновик».")
        if not self.human:
            picker.locator("#selection button").click()
        picker.locator("main [role=status]").wait_for()
        self.observe(picker, "Ничего не добавлено. Название «Сборка» осталось, первый вопрос снят с выбора, первый балл теперь за работу с людьми.")
        expect(picker.locator("main [role=status]")).to_contain_text("Ничего не добавлено")
        expect(picker.locator("#id_title")).to_have_value("Сборка")
        expect(card.get_by_role("checkbox")).not_to_be_checked()
        expect(card.locator("li").first).to_contain_text("Работа с людьми")

    def draft(self, ids):
        path = f"/teacher/{ids[0]}/{ids[1]}/"
        first, second = self.page("teacher", path), self.page("teacher", path)
        self.begin(first, "Проверьте, сохранится ли первая правка при отправке старой формы.")
        for page, text, target in ((first, "Первая", ".draft-rows"), (second, "Вторая", "main [role=alert]")):
            self.show(page, f"В поле «Вопрос» замените всю формулировку словом «{text}» без кавычек. Нажмите «Сохранить».")
            if not self.human:
                page.fill("#id_prompt", text)
                page.locator("main form button.primary").click()
            page.locator(target).wait_for()
        self.observe(second, "Видно предупреждение об устаревшей странице. В колонке «Сохранено» — «Первая», в вашей форме — «Вторая».")
        expect(second.locator("main [role=alert]")).to_contain_text("устарела")
        expect(second.locator("main .two p")).to_have_text(["Первая", "Вторая"])

    def archive(self, test_id):
        teacher = self.page("teacher", f"/teacher/{test_id}/")
        pupil = self.page("student", "/student/")
        start = pupil.locator(f'main form[action="/tests/{test_id}/start/"] button')
        self.begin(pupil, "Начните тест, уберите его в архив преподавателем и завершите начатую попытку.")
        self.show(pupil, "В списке доступных тестов найдите «Проверка» и нажмите «Начать».")
        if not self.human:
            start.click()
        pupil.locator(".quiz").wait_for()
        self.show(pupil, "Выберите первый ответ и нажмите «Далее».")
        if not self.human:
            pupil.locator(".choice").first.click()
            pupil.locator(".quiz button.primary").click()
        expect(pupil.locator(".quiz b").first).to_have_text("Вопрос 2 из 2")
        self.show(teacher, "В кабинете преподавателя нажмите «В архив».")
        if not self.human:
            teacher.locator('button[value="archive"]').click()
        teacher.wait_for_url("**/teacher/")
        self.show(pupil, "Нажмите «В кабинет» над вопросом. В разделе «Начатые тесты» нажмите «Продолжить».")
        if not self.human:
            pupil.locator(".back").click()
        expect(start).to_have_text("Продолжить")
        if not self.human:
            start.click()
        expect(pupil.locator(".quiz b").first).to_have_text("Вопрос 2 из 2")
        self.show(pupil, "Выберите второй ответ и нажмите «Завершить тест».")
        if not self.human:
            pupil.locator(".choice").nth(1).click()
            pupil.locator(".quiz button.primary").click()
        pupil.locator(".result").wait_for()
        self.show(pupil, "Убедитесь, что два направления получили по 50%. Нажмите «В кабинет» над результатом.")
        expect(pupil.locator(".score span").filter(has_text="50%")).to_have_count(2)
        if not self.human:
            pupil.locator(".back").click()
        pupil.wait_for_url("**/student/")
        self.observe(pupil, "Тест «Проверка» есть в истории. Начать его снова нельзя. В результате были два направления по 50%.")
        history = pupil.locator('a.line[href^="/results/"]').filter(has_text="Проверка")
        expect(history).to_have_count(1)
        expect(start).to_have_count(0)

    def report(self, test_id):
        page = self.page("teacher", "/teacher/")
        self.begin(page, "Сверьте отчёт преподавателя с выгрузкой за один день.")
        self.show(page, "В результатах выберите «Профессия по интересам». Обе даты — 10.12.2026. Нажмите «Применить».")
        if not self.human:
            page.select_option("#id_test", str(test_id))
            page.fill("#id_date_from", DAY)
            page.fill("#id_date_to", DAY)
            page.get_by_role("button", name="Применить").click()
        expect(page.locator("a.report-row")).to_have_count(1)
        with page.expect_download(timeout=self.timeout) as download:
            self.show(page, "Нажмите «Скачать Excel». Данные скачанного файла появятся сверху.")
            if not self.human:
                page.get_by_role("button", name="Скачать Excel").click()
        data = list(load_workbook(BytesIO(download.value.path().read_bytes())).active.values)
        assert len(data) > 1, "В Excel нет строк данных"
        self.observe(page, f"В Excel строк данных — {len(data)-1}. Тест «{data[1][3]}», баллы {data[1][4:8]}. "
                     "Сверьте с сайтом. Ожидаются одна строка выбранного теста и сумма 6.")
        expect(page.locator("a.report-row")).to_contain_text(REPORT_TITLE)
        expect(page.locator(".ring strong")).to_have_text("6")
        expect(page.locator("#id_date_from")).to_have_value(DAY)
        expect(page.locator("#id_date_to")).to_have_value(DAY)
        assert len(data) == 2 and data[1][2:4] == (test_id, REPORT_TITLE)
        assert data[1][0].date().isoformat() == DAY and sum(data[1][4:8]) == 6


def check_resizing(page, folder, name):
    """Resize the Edge window itself. Setting the page viewport would hide the original bug."""
    folder.mkdir(exist_ok=True)
    session = page.context.new_cdp_session(page)
    try:
        window = session.send("Browser.getWindowForTarget")["windowId"]
        widths = []
        for width, height in ((1360, 940), (640, 740), (1280, 900)):
            session.send("Browser.setWindowBounds", {
                "windowId": window, "bounds": {"width": width, "height": height},
            })
            narrow = width < 760
            page.wait_for_function("compact => (innerWidth < 760) === compact", arg=narrow)
            widths.append(page.evaluate("innerWidth"))
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.locator("#menu").is_visible() == narrow
            if name == "bank":
                expect(page.locator(".bank-layout")).to_have_css("display", "flex" if narrow else "grid")
            if name == "editor":
                expect(page.locator(".edit-options")).to_have_css("display", "block" if narrow else "grid")
            if width != 1360:
                page.screenshot(path=folder / f"{name}-{width}.png")
        print(f"{name} · ширина страницы {widths}", flush=True)
    finally:
        session.detach()


def elapsed(start):
    return round(perf_counter() - start, 6)


@pytest.mark.parametrize("number,case,method", list(schedule(MODE, ROUNDS)))
def test_observation(live_server, settings, number, case, method):
    settings.DEBUG = True
    row = dict(series=Path(os.environ["STUDY_CSV"]).stem, commit=os.environ["STUDY_COMMIT"],
               mode=MODE, rounds=ROUNDS, round=number,
               case=case, method=method, status="failed")
    print(f"\n{number}/{ROUNDS} · {CASES[case]} · {METHODS[method]}", flush=True)
    try:
        setup = perf_counter()
        target = prepare(case)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=method != "manual")
            try:
                trial = Trial(browser, live_server.url, row, setup)
                expect.set_options(timeout=trial.timeout)
                try:
                    getattr(trial, case)(target)
                finally:
                    if hasattr(trial, "check"):
                        row["check_s"] = elapsed(trial.check)
                    elif hasattr(trial, "start"):
                        row["action_s"] = elapsed(trial.start)
            finally:
                browser.close()
        # The database check is common to both methods and outside the time interval.
        if case == "bank":
            assert not Assessment.objects.filter(title="Сборка").exists()
            assert BankQuestion.objects.get(pk=target).choices.first().weights == {"people": 1}
        elif case == "draft":
            assert Assessment.objects.get(pk=target[0]).questions.get().prompt == "Первая"
        elif case == "archive":
            attempt = Attempt.objects.get(test_id=target)
            assert attempt.test.is_archived and attempt.submitted_at
            assert attempt.result.scores == dict(tech=1, science=1, design=0, people=0)
        row["status"] = "passed"
    finally:
        with Path(os.environ["STUDY_CSV"]).open("a", encoding="utf-8", newline="") as output:
            csv.DictWriter(output, fieldnames=FIELDS).writerow(row)
