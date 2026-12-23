"""Optional live browser checks. Run with python -m pytest -q assessments/browser_checks.py."""

from io import BytesIO
from unittest.mock import patch

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from openpyxl import load_workbook
from playwright.sync_api import expect, sync_playwright

from accounts.models import User
from .builder import BANK_PAGE_SIZE
from .models import BankQuestion, Test as Assessment


@override_settings(DEBUG=True, SMS_BACKEND="console", SMS_CODE_SECRET="local-test")
class BrowserChecks(StaticLiveServerTestCase):
    def assert_fits(self, page):
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), page.url)

    def test_student_reviews_stale_answer_and_can_change_it(self):
        call_command("seed_demo", verbosity=0)
        exam = Assessment.objects.order_by("pk").first()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                context = browser.new_context()
                context.set_default_timeout(7000)
                first, second = context.new_page(), context.new_page()
                first.goto(self.live_server_url + "/login/")
                first.locator('main form[action="/demo/student/"] button').click()
                first.locator(f'form[action="/tests/{exam.pk}/start/"] button').click()
                second.goto(first.url)
                first.locator(".choice").first.click()
                first.get_by_role("button", name="Далее").click()
                expect(first.locator(".quiz b").first).to_contain_text("Вопрос 2")
                proposed = second.locator(".choice").nth(1)
                text = proposed.inner_text().strip()
                proposed.click()
                second.get_by_role("button", name="Далее").click()
                expect(second.get_by_role("alert")).to_contain_text(text)
                expect(second.get_by_role("radio").first).to_be_checked()
                for width in (1440, 390):
                    second.set_viewport_size({"width": width, "height": 844})
                    self.assert_fits(second)
                proposed.click()
                second.get_by_role("button", name="Далее").click()
                second.get_by_role("button", name="Назад").click()
                expect(second.get_by_role("radio").nth(1)).to_be_checked()
            finally:
                browser.close()

    def test_teacher_resolves_ambiguous_questions_before_copy(self):
        call_command("seed_demo", verbosity=0)
        original = BankQuestion.objects.order_by("-pk").first()
        duplicate = BankQuestion.objects.create(created_by=original.created_by, prompt=original.prompt)
        for option in original.choices.all():
            duplicate.choices.create(position=option.position, text=option.text,
                                     weights={"people": 1} if option.position == 1 else option.weights)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                page = browser.new_page()
                page.set_default_timeout(7000)
                page.goto(self.live_server_url + "/login/")
                page.locator('main form[action="/demo/teacher/"] button').click()
                page.get_by_role("link", name="Банк вопросов").click()
                page.fill("#id_title", "Сверка вариантов")
                boxes = page.get_by_role("checkbox")
                boxes.first.check()
                boxes.nth(1).check()
                create = page.get_by_role("button", name="Создать черновик")
                create.click()
                expect(page.get_by_role("status")).to_contain_text("одинаковой формулировке")
                expect(page.locator("details[open]")).to_have_count(2)
                expect(page.locator("#id_title")).to_have_value("Сверка вариантов")
                expect(page.locator("[data-count]")).to_have_text("2")
                for width in (1440, 390):
                    page.set_viewport_size({"width": width, "height": 844})
                    self.assert_fits(page)
                boxes.nth(1).uncheck()
                create.click()
                expect(page.locator(".draft-rows li")).to_have_count(1)
                page.locator(".draft-rows").get_by_role("link", name="Изменить").click()
                expect(page.locator("#id_key1")).to_have_value("people")
            finally:
                browser.close()

    def test_pages_reflow_with_long_content(self):
        call_command("seed_demo", verbosity=0)
        exam = Assessment.objects.order_by("pk").first()
        exam.title = "Профориентация" * 12
        exam.save()
        question = exam.questions.first()
        question.prompt = "Направление" * 16
        question.save()
        question.choices.filter(position=1).update(text="Вариант" * 40)
        pupil = User.objects.get(is_demo=True, role=User.Role.STUDENT)
        pupil.profile.first_name = "Пример" * 15
        pupil.profile.save()
        attempt = pupil.attempts.create(test=exam)
        result = exam.attempts.get(submitted_at__isnull=False).result
        pages = {
            None: ["home", "login", "register", "reset", "assistant"],
            "student": ["student", "profile", ("take", attempt.pk, question.position), ("result", result.pk)],
            "teacher": ["teacher", "bank", "bank_create", "create_test", ("edit_test", exam.pk),
                        ("preview", exam.pk), ("result", result.pk)],
        }
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                for role, routes in pages.items():
                    page = browser.new_page()
                    page.set_default_timeout(7000)
                    if role:
                        page.goto(self.live_server_url + "/login/")
                        page.locator(f'main form[action="/demo/{role}/"] button').click()
                        page.wait_for_url(f"**/{role}/")
                    for route in routes:
                        name, *args = (route,) if isinstance(route, str) else route
                        response = page.goto(self.live_server_url + reverse(name, args=args))
                        self.assertEqual(response.status, 200)
                        self.assertIsNone(response.request.redirected_from)
                        for width in (1440, 1024, 768, 390, 320):
                            with self.subTest(role=role, page=name, width=width):
                                page.set_viewport_size({"width": width, "height": 860})
                                page.evaluate("document.fonts.ready")
                                self.assert_fits(page)
                                overflow = page.locator("main").evaluate("box => box.scrollWidth - box.clientWidth")
                                self.assertLessEqual(overflow, 1, f"Content overflows main on {name} at {width}px")
                    page.close()
            finally:
                browser.close()

    def test_build_preview_and_archive(self):
        call_command("seed_demo", verbosity=0)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                page = browser.new_page()
                page.set_default_timeout(7000)
                page.goto(self.live_server_url + "/login/")
                page.locator('main form[action="/demo/teacher/"] button').click()
                for width in (1440, 390):
                    with self.subTest(width=width):
                        page.set_viewport_size({"width": width, "height": 844})
                        title = f"Конструктор {width}"
                        page.get_by_role("link", name="Банк вопросов").click()
                        self.assert_fits(page)
                        items = page.locator(".bank-item:visible")
                        expect(items).to_have_count(15)
                        page.select_option("[data-scope]", "shared")
                        expect(items).to_have_count(0)
                        page.select_option("[data-scope]", "mine")
                        items.first.get_by_role("checkbox").check()
                        page.fill("[data-search]", "КОМАНДЕ")
                        expect(items).to_have_count(4)
                        items.last.get_by_role("checkbox").check()
                        last_prompt = items.last.locator(".pick").inner_text().strip()
                        expect(page.locator("[data-count]")).to_have_text("2")
                        page.fill("#id_title", title)
                        page.get_by_role("button", name="Создать черновик").click()
                        rows = page.locator(".draft-rows li")
                        expect(rows).to_have_count(2)
                        self.assert_fits(page)
                        page.fill("#id_description", "Обновлённое описание")
                        if width > 600:
                            rows.first.locator("[draggable]").drag_to(rows.last)
                        else:
                            rows.last.get_by_role("button", name="Выше").click()
                        page.get_by_role("button", name="Сохранить порядок").click()
                        expect(rows.first).to_contain_text(last_prompt)
                        expect(page.locator("#id_description")).to_have_value("Обновлённое описание")
                        page.get_by_role("link", name="Предпросмотр").click()
                        expect(page.locator("legend:visible")).to_have_text(last_prompt)
                        self.assert_fits(page)
                        page.locator(".choice").first.click()
                        page.get_by_role("button", name="Далее").click()
                        page.get_by_role("button", name="Назад").click()
                        expect(page.get_by_role("radio").first).to_be_checked()
                        page.locator(".back").click()
                        rows.first.get_by_role("link", name="Удалить").click()
                        page.get_by_role("button", name="Удалить вопрос").click()
                        expect(rows).to_have_count(1)
                        page.locator('button[value="publish"]').click()
                        expect(page.locator('button[value="unpublish"]')).to_be_visible()
                        page.get_by_role("button", name="В архив").click()
                        page.get_by_role("link", name="Архив").click()
                        page.fill("[data-search]", title)
                        expect(page.locator(".test-tile:visible")).to_have_count(1)
                        page.locator(".test-tile:visible").click()
                        page.get_by_role("button", name="Восстановить").click()
                        page.select_option("[data-sort]", "oldest")
                        expect(page.locator(".test-tile").last).to_contain_text(title)
            finally:
                browser.close()

    def test_select_across_bank_pages_and_filters(self):
        call_command("seed_demo", verbosity=0)
        teacher = User.objects.get(is_demo=True, role=User.Role.TEACHER)
        source = teacher.bank_questions.order_by("pk").first()
        for i in range(BANK_PAGE_SIZE):
            question = BankQuestion.objects.create(created_by=teacher, prompt=f"Пример {i}", topic="Проверка")
            for answer in source.choices.all():
                question.choices.create(text=answer.text, weights=answer.weights, position=answer.position)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                page = browser.new_page()
                page.set_default_timeout(7000)
                page.goto(self.live_server_url + "/login/")
                page.locator('main form[action="/demo/teacher/"] button').click()
                page.get_by_role("link", name="Банк вопросов").click()
                for width in (320, 390, 1440):
                    page.set_viewport_size({"width": width, "height": 844})
                    page.goto(self.live_server_url + "/teacher/bank/")
                    self.assert_fits(page)
                    page.get_by_role("checkbox").first.check()
                    page.get_by_role("button", name="Далее").click()
                    expect(page.locator(".bank-pages")).to_contain_text("Страница 2")
                    expect(page.locator("[data-count]")).to_have_text("1")
                    expect(page.locator(".errorlist")).to_have_count(0)
                    page.get_by_role("checkbox").last.check()
                    page.fill("#id_title", f"Сборка {width}")
                    page.get_by_role("searchbox").fill("ПРИМЕР")
                    page.get_by_role("button", name="Найти").click()
                    expect(page.locator(".bank-item")).to_have_count(BANK_PAGE_SIZE)
                    expect(page.get_by_role("checkbox").first).to_be_checked()
                    expect(page.locator("#id_title")).to_have_value(f"Сборка {width}")
                    expect(page.locator("[data-count]")).to_have_text("2")
                    page.get_by_role("checkbox").first.uncheck()
                    expect(page.locator("[data-count]")).to_have_text("1")
                    page.get_by_role("checkbox").last.check()
                    page.get_by_role("searchbox").fill("")
                    page.get_by_role("combobox").select_option("selected")
                    page.get_by_role("button", name="Найти").click()
                    expect(page.locator(".bank-item")).to_have_count(2)
                    expect(page.locator('input[name="questions"]:checked')).to_have_count(2)
                    self.assertGreaterEqual(page.get_by_role("combobox").bounding_box()["width"], 180)
                    self.assert_fits(page)
                    page.get_by_role("button", name="Создать черновик").click()
                    expect(page.locator(".draft-rows li")).to_have_count(2)
                    expect(page.locator(".draft-rows")).to_contain_text(source.prompt)
                    expect(page.locator(".draft-rows")).to_contain_text("Пример 0")
            finally:
                browser.close()

    def test_stale_selection_and_question_in_two_tabs(self):
        call_command("seed_demo", verbosity=0)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                context = browser.new_context()
                context.set_default_timeout(7000)
                first = context.new_page()
                second = context.new_page()
                first.set_viewport_size({"width": 1440, "height": 900})
                second.set_viewport_size({"width": 390, "height": 844})
                first.goto(self.live_server_url + "/login/")
                first.locator('main form[action="/demo/teacher/"] button').click()
                first.get_by_role("link", name="Банк вопросов").click()
                second.goto(first.url)
                card = second.locator(".bank-item").first
                card.get_by_role("checkbox").check()
                second.fill("#id_title", "Тест в двух вкладках")
                first.locator(".bank-actions a").first.click()
                first.select_option("#id_key1", "people")
                first.get_by_role("button", name="Сохранить в банк").click()
                first.wait_for_url("**/teacher/bank/")
                second.locator("#selection button").click()
                expect(second.get_by_role("status")).to_contain_text("Ничего не добавлено")
                expect(second.locator("#id_title")).to_have_value("Тест в двух вкладках")
                expect(card.locator("li").first).to_contain_text("Работа с людьми")
                expect(card.get_by_role("checkbox")).not_to_be_checked()
                self.assert_fits(second)
                card.get_by_role("checkbox").check()
                second.locator("#selection button").click()
                second.locator(".draft-rows").get_by_role("link", name="Изменить").click()
                expect(second.locator("#id_key1")).to_have_value("people")
                first.goto(second.url)
                first.fill("#id_prompt", "Первая редакция")
                first.locator("main form button.primary").click()
                expect(first.locator(".draft-rows")).to_contain_text("Первая редакция")
                second.fill("#id_prompt", "Предложение второй вкладки")
                second.locator("main form button.primary").click()
                expect(second.get_by_role("alert")).to_contain_text("устарела")
                expect(second.locator("main")).to_contain_text("Первая редакция")
                expect(second.locator("main")).to_contain_text("Предложение второй вкладки")
                for width in (390, 1440):
                    second.set_viewport_size({"width": width, "height": 844})
                    self.assert_fits(second)
                with context.expect_page() as popup:
                    second.get_by_role("link", name="Открыть актуальную версию").click()
                expect(popup.value.locator("#id_prompt")).to_have_value("Первая редакция")
            finally:
                browser.close()

    def test_teacher_filters_details_and_excel(self):
        call_command("seed_demo", verbosity=0)
        selected = Assessment.objects.order_by("pk").first()
        date = selected.attempts.get().result.calculated_at.date().isoformat()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                page = browser.new_page()
                page.set_default_timeout(7000)
                page.goto(self.live_server_url + "/login/")
                page.locator('main form[action="/demo/teacher/"] button').click()
                rows = page.locator("a.report-row")
                for width in (1440, 390):
                    with self.subTest(width=width):
                        page.set_viewport_size({"width": width, "height": 900})
                        expect(rows).to_have_count(3)
                        self.assert_fits(page)
                        page.select_option("#id_test", str(selected.pk))
                        page.fill("#id_date_from", date)
                        page.fill("#id_date_to", date)
                        page.get_by_role("button", name="Применить").click()
                        expect(rows).to_have_count(1)
                        expect(rows).to_contain_text(selected.title)
                        expect(page.locator(".ring strong")).to_have_text("6")
                        self.assert_fits(page)
                        rows.click()
                        page.get_by_role("link", name="К результатам").click()
                        expect(page.locator("#id_test")).to_have_value(str(selected.pk))
                        expect(page.locator("#id_date_to")).to_have_value(date)
                        with page.expect_download() as downloaded:
                            page.get_by_role("button", name="Скачать Excel").click()
                        data = downloaded.value.path().read_bytes()
                        sheet = load_workbook(BytesIO(data)).active
                        self.assertEqual(sheet.max_row, 2)
                        self.assertEqual(sheet["D2"].value, selected.title)
                        self.assertEqual(sum(list(sheet.values)[1][4:8]), 6)
                        page.get_by_role("link", name="Сбросить").click()
                        expect(rows).to_have_count(3)
            finally:
                browser.close()

    def test_student_and_teacher(self):
        call_command("seed_demo", verbosity=0)
        test = Assessment.objects.order_by("pk").first()
        count = test.questions.count()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                for width, height in [(1440, 900), (390, 844)]:
                    with self.subTest(width=width):
                        viewport = {"width": width, "height": height}
                        student = browser.new_page(viewport=viewport)
                        teacher = browser.new_page(viewport=viewport)
                        for page, role in [(student, "student"), (teacher, "teacher")]:
                            page.set_default_timeout(7000)
                            page.goto(self.live_server_url + "/login/")
                            page.locator(f'main form[action="/demo/{role}/"] button').click()
                            page.wait_for_url(f"**/{role}/")
                        student.locator(f'form[action="/tests/{test.pk}/start/"] button').click()
                        student.locator(".choice").first.click()
                        student.get_by_role("button", name="Далее").click()
                        teacher.locator(f'a[href="/teacher/{test.pk}/"]').click()
                        teacher.locator('button[value="unpublish"]').click()
                        expect(teacher.locator('button[value="publish"]')).to_be_visible()
                        self.assert_fits(teacher)
                        student.locator(".back").click()
                        resume = student.get_by_role("button", name="Продолжить")
                        expect(resume).to_be_visible()
                        self.assert_fits(student)
                        resume.click()
                        for number in range(2, count + 1):
                            expect(student.locator(".quiz b").first).to_have_text(f"Вопрос {number} из {count}")
                            student.locator(".choice").first.click()
                            if number < count:
                                student.get_by_role("button", name="Далее").click()
                        with override_settings(PDF_FONT="missing-review-font.ttf"):
                            student.get_by_role("button", name="Завершить тест").click()
                            retry = student.get_by_role("button", name="Получить сертификат")
                            expect(retry).to_be_visible()
                            self.assert_fits(student)
                        retry.click()
                        with student.expect_download() as downloaded:
                            student.get_by_role("link", name="Скачать PDF").click()
                        self.assertTrue(downloaded.value.path().read_bytes().startswith(b"%PDF"))
                        self.assert_fits(student)
                        teacher.locator('button[value="publish"]').click()
                        expect(teacher.locator('button[value="unpublish"]')).to_be_visible()
                        student.close()
                        teacher.close()
            finally:
                browser.close()

    @patch("accounts.verification.get_sms_gateway")
    def test_timeout_on_mobile(self, gateway):
        send = gateway.return_value.send_code
        send.side_effect = TimeoutError()
        phone = "+12025550191"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                page = browser.new_page(viewport={"width": 390, "height": 844})
                page.set_default_timeout(7000)
                page.goto(self.live_server_url + "/register/")
                page.fill("#id_phone", phone)
                for name in ("password", "repeat"):
                    page.fill(f"#id_{name}", "Registration-42!")
                page.get_by_role("button", name="Получить код").click()
                expect(page.get_by_role("status")).to_contain_text("Если код пришёл")
                self.assert_fits(page)
                page.fill("#id_code", send.call_args.args[1])
                page.get_by_role("button", name="Подтвердить").click()
                page.wait_for_url("**/login/")
            finally:
                browser.close()
        send.assert_called_once()
        self.assertIsNotNone(User.objects.get(phone=phone).phone_verified_at)
