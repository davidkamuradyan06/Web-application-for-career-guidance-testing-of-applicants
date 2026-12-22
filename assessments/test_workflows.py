from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from awards.models import Award
from .models import Result, Test as Assessment


@override_settings(DEBUG=True)
class DemoTests(TestCase):
    def setUp(self):
        call_command("seed_demo", verbosity=0)

    def test_seed_is_repeatable_and_demo_requires_debug(self):
        call_command("seed_demo", verbosity=0)
        self.assertEqual(User.objects.filter(is_demo=True).count(), 2)
        self.assertEqual(Assessment.objects.count(), 3)
        self.assertEqual(Result.objects.count(), 3)
        self.assertEqual(Award.objects.count(), 4)
        url = reverse("demo", args=["student"])
        self.client.post(url)
        self.assertEqual(self.client.get(reverse("student")).status_code, 200)
        self.assertEqual(self.client.get(reverse("teacher")).status_code, 403)
        with override_settings(DEBUG=False):
            self.assertEqual(self.client.post(url).status_code, 404)
            self.assertEqual(self.client.get(reverse("student")).status_code, 302)

    def test_private_results_and_documents(self):
        user = User.objects.create_user("+12025550199", phone_verified_at=timezone.now())
        self.client.force_login(user)
        result = Result.objects.first()
        self.assertEqual(self.client.get(reverse("result", args=[result.pk])).status_code, 404)
        serial = result.awards.first().serial
        self.assertEqual(self.client.get(reverse("download", args=[serial])).status_code, 404)

    def test_final_answer_cannot_be_replayed(self):
        test = Assessment.objects.first()
        self.client.post(reverse("demo", args=["student"]))
        response = self.client.post(reverse("start", args=[test.pk]))
        for question in test.questions.all():
            url = response.url
            data = {"choice": question.choices.first().pk}
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(url, data)
        self.assertEqual(self.client.post(url, data).url, response.url)
        self.assertEqual(Result.objects.count(), 4)
        self.assertEqual(Award.objects.count(), 5)
        self.assertTrue(bytes(Award.objects.last().pdf).startswith(b"%PDF"))
