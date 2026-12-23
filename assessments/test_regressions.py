from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.core.management import call_command
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from awards.models import Award
from .models import Attempt, Result, Test as Assessment
from .services import calculate_scores


def make_test(*positions):
    teacher = User.objects.create_user("+12025550180", role=User.Role.TEACHER, phone_verified_at=timezone.now())
    test = Assessment.objects.create(created_by=teacher, title="Проверка", is_published=True)
    for position in positions:
        question = test.questions.create(position=position, prompt=f"Вопрос {position}")
        for i, key in enumerate(("tech", "science", "design", "people"), 1):
            question.choices.create(position=i, text=f"Ответ {i}", weights={key: 1})
    return test


def student(phone="+12025550181"):
    return User.objects.create_user(phone, phone_verified_at=timezone.now())


class CertificateTests(TransactionTestCase):
    def test_font_failure_and_concurrent_retries(self):
        test = make_test(*range(1, 7))
        owner = student()
        self.client.force_login(owner)
        response = self.client.post(reverse("start", args=[test.pk]))
        for question in test.questions.all():
            with override_settings(PDF_FONT="missing-review-font.ttf"):
                response = self.client.post(response.url, {"choice": question.choices.first().pk})
        attempt = Attempt.objects.get()
        self.assertEqual(attempt.answers.count(), 6)
        self.assertIsNotNone(attempt.submitted_at)
        result = Result.objects.get()
        self.assertEqual(result.scores["tech"], 6)
        self.assertRedirects(response, reverse("result", args=[result.pk]))
        self.assertFalse(Award.objects.exists())
        self.assertContains(self.client.get(response.url), "Получить сертификат")
        retry = reverse("retry_certificate", args=[result.pk])
        self.assertEqual(self.client.get(retry).status_code, 405)
        other = Client()
        other.force_login(student("+12025550182"))
        self.assertEqual(other.post(retry).status_code, 404)
        with override_settings(PDF_FONT="missing-review-font.ttf"):
            self.assertRedirects(self.client.post(retry), response.url)
        self.assertFalse(Award.objects.exists())

        barrier = Barrier(2)

        def issue(_):
            try:
                client = Client()
                client.force_login(User.objects.get(pk=owner.pk))
                barrier.wait(timeout=10)
                return client.post(retry).url
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(issue, range(2))), [response.url] * 2)
        award = Award.objects.get()
        self.assertTrue(bytes(award.pdf).startswith(b"%PDF"))
        self.client.post(retry)
        same = Award.objects.get()
        self.assertEqual((same.serial, same.pdf), (award.serial, award.pdf))
        self.assertEqual(Result.objects.count(), 1)
        self.assertEqual(other.get(reverse("download", args=[award.serial])).status_code, 404)


class AssessmentTests(TestCase):
    def setUp(self):
        self.test = make_test(10, 20)
        self.student = student()
        self.client.force_login(self.student)
        self.teacher = Client()
        self.teacher.force_login(self.test.created_by)
        self.start = reverse("start", args=[self.test.pk])
        self.edit = reverse("edit_test", args=[self.test.pk])
        self.first, self.last = self.test.questions.all()

    def post_test(self, data, **kwargs):
        self.test.refresh_from_db()
        return self.teacher.post(self.edit, {**data, "revision": self.test.revision}, **kwargs)

    def test_scoring(self):
        scores = calculate_scores([{"tech": 1}, {"science": 1}, {"tech": 1}])
        self.assertEqual(scores, {"tech": 2, "science": 1, "design": 0, "people": 0})

    def test_empty_test_cannot_be_published(self):
        self.test.is_published = False
        self.test.save()
        self.test.questions.all().delete()
        response = self.post_test({"action": "publish"}, follow=True)
        self.assertContains(response, "Добавьте хотя бы один вопрос")
        self.test.refresh_from_db()
        self.assertFalse(self.test.is_published)

    def test_bad_question_can_be_repaired_in_draft(self):
        self.post_test({"action": "unpublish"})
        self.first.choices.update(weights= ["invalid"])
        url = reverse("edit_question", args=[self.test.pk, self.first.pk])
        self.assertContains(self.teacher.get(url), "Выберите направление")
        self.test.refresh_from_db()
        data = {"prompt": "Исправлено", "revision": self.test.revision}
        for i, key in enumerate(("tech", "science", "design", "people"), 1):
            data[f"text{i}"] = f"Вариант {i}"
            data[f"key{i}"] = key
        self.assertRedirects(self.teacher.post(url, data), self.edit)
        self.post_test({"action": "publish"})
        self.assertEqual(self.client.post(self.start).status_code, 302)

    def test_admin_cannot_rewrite_or_delete_history(self):
        self.client.post(self.start)
        attempt = Attempt.objects.get()
        with self.captureOnCommitCallbacks(execute=True):
            for question in (self.first, self.last):
                self.client.post(reverse("take", args=[attempt.pk, question.position]),
                                 {"choice": question.choices.first().pk})
        admin = Client()
        admin.force_login(User.objects.create_superuser("+12025550183", "admin-test-only"))
        change = reverse("admin:assessments_test_change", args=[self.test.pk])
        self.assertEqual(admin.get(change).status_code, 200)
        details = admin.get(reverse("admin:assessments_question_change", args=[self.first.pk]))
        inline, = details.context["inline_admin_formsets"]
        self.assertFalse(inline.has_add_permission)
        self.assertFalse(inline.has_change_permission)
        self.assertContains(details, self.first.choices.first().text)
        response = admin.post(change, {"title": "Изменено", "created_by": self.test.created_by_id})
        self.assertEqual(response.status_code, 403)
        self.test.refresh_from_db()
        self.assertEqual(self.test.title, "Проверка")
        for obj in [self.test, self.first, attempt, attempt.answers.first(), attempt.result, Award.objects.get()]:
            name = obj._meta.label_lower.replace(".", "_")
            for action in ("delete", "change"):
                url = reverse(f"admin:{name}_{action}", args=[obj.pk])
                self.assertEqual(admin.post(url, {"post": "yes"}).status_code, 403)
            url = reverse(f"admin:{name}_changelist")
            admin.post(url, {"action": "delete_selected", "_selected_action": obj.pk, "post": "yes"})
            self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())
        self.post_test({"action": "unpublish"})
        self.assertEqual(self.post_test({"title": "Изменено"}).status_code, 403)
        copy = self.post_test({"action": "copy"})
        self.assertEqual(self.teacher.post(copy.url, {"title": "Новая версия", "revision": 1}).status_code, 302)

    def test_bad_options_cannot_be_published_or_started(self):
        choice = self.first.choices.first()
        for weights in ({}, {"other": 1}, {"tech": "1"}, {"tech": True}, {"tech": 2}, ["tech"]):
            with self.subTest(weights=weights):
                choice.weights = weights
                choice.save()
                self.assertEqual(self.client.post(self.start).status_code, 404)
                self.assert_publication_blocked()
        choice.weights = {"tech": 1}
        choice.text = " ОТВЕТ 2 "
        choice.save()
        self.assert_publication_blocked()
        choice.delete()
        self.assert_publication_blocked()
        self.assertFalse(Attempt.objects.exists())

    def assert_publication_blocked(self):
        self.test.is_published = False
        self.test.save()
        response = self.post_test({"action": "publish"}, follow=True)
        self.assertContains(response, "Вопрос 1")
        self.test.refresh_from_db()
        self.assertFalse(self.test.is_published)
        self.test.is_published = True
        self.test.save()

    def test_zero_scores_have_no_leaders(self):
        attempt = Attempt.objects.create(student=self.student, test=self.test, submitted_at=timezone.now())
        result = Result.objects.create(attempt=attempt, scores={"tech": 0, "design": 0})
        page = self.client.get(reverse("result", args=[result.pk]))
        self.assertEqual(page.context["leaders"], [])
        self.assertContains(page, "Недостаточно данных")

    def test_publish_twice_and_resume_hidden_test(self):
        self.client.post(self.start)
        for action, expected in (("unpublish", False), ("publish", True), ("unpublish", False)):
            for _ in range(2):
                self.assertRedirects(self.post_test({"action": action}), self.edit)
                self.test.refresh_from_db()
                self.assertEqual(self.test.is_published, expected)
        self.assertContains(self.client.get(reverse("student")), self.start)
        self.assertEqual(self.client.post(self.start).status_code, 302)
        stranger = Client()
        stranger.force_login(student("+12025550182"))
        self.assertEqual(stranger.post(self.start).status_code, 404)
        self.assertEqual(Attempt.objects.count(), 1)
        first = self.client.post(self.start)
        last = self.client.post(first.url, {"choice": self.first.choices.first().pk})
        self.client.post(last.url, {"choice": self.last.choices.first().pk})
        self.assertEqual(Result.objects.count(), 1)
        self.assertEqual(self.client.post(self.start).status_code, 404)

    def test_resume_with_nonconsecutive_positions_and_tie(self):
        first = self.client.post(self.start)
        last = self.client.post(first.url, {"choice": self.first.choices.first().pk})
        data = {"choice": self.last.choices.get(position=2).pk}
        self.client.post(last.url, dict(data, previous=""))
        self.assertRedirects(self.client.post(self.start), last.url)
        result = self.client.post(last.url, data, follow=True)
        self.assertEqual(result.context["result"].scores, {"tech": 1, "science": 1, "design": 0, "people": 0})
        self.assertEqual([row["percent"] for row in result.context["leaders"]], [50, 50])


@override_settings(DEBUG=True)
class SeedTests(TestCase):
    def test_matching_draft_is_preserved(self):
        call_command("seed_demo", verbosity=0)
        original = Assessment.objects.first()
        draft = Assessment.objects.create(title=original.title, created_by=original.created_by, description="Мой текст")
        documents = list(Award.objects.order_by("pk").values_list("serial", "pdf"))
        call_command("seed_demo", verbosity=0)
        draft.refresh_from_db()
        self.assertEqual(draft.description, "Мой текст")
        self.assertFalse(draft.is_published)
        self.assertEqual(Assessment.objects.count(), 4)
        self.assertEqual(Result.objects.count(), 3)
        self.assertEqual(list(Award.objects.order_by("pk").values_list("serial", "pdf")), documents)
