"""Optional live browser checks. Run with manage.py test assessments.browser_checks."""

from unittest.mock import patch

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.test import override_settings
from playwright.sync_api import expect, sync_playwright

from accounts.models import User
from .models import Test as Assessment


@override_settings(DEBUG=True, SMS_BACKEND="console", SMS_CODE_SECRET="local-test")
class BrowserChecks(StaticLiveServerTestCase):
    def assert_fits(self, page):
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), page.url)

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
