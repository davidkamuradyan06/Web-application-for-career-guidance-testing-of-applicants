from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from awards.models import Award

from .models import Answer, Attempt, Choice, Question, Result, Test as Assessment


class AssessmentSchemaTests(TestCase):
    def test_completed_attempt_can_store_scores_and_a_document(self):
        user_model = get_user_model()
        teacher = user_model.objects.create_user("+79000000001", role=user_model.Role.TEACHER)
        student = user_model.objects.create_user("+79000000002")
        test = Assessment.objects.create(title="Демонстрационный тест", created_by=teacher)
        question = Question.objects.create(test=test, prompt="Вопрос", position=1)
        choice = Choice.objects.create(question=question, text="Вариант", position=1, weights={"scale": 1})
        attempt = Attempt.objects.create(student=student, test=test)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Choice.objects.create(question=question, text="Пятый вариант", position=5)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Attempt.objects.create(student=student, test=test)

        Answer.objects.create(attempt=attempt, question=question, choice=choice)
        attempt.submitted_at = timezone.now()
        attempt.save(update_fields=["submitted_at"])
        result = Result.objects.create(attempt=attempt, scores={"scale": 1})
        award = Award.objects.create(
            result=result,
            kind=Award.Kind.CERTIFICATE,
            recipient_name="Иван Иванов",
            issued_at=timezone.now(),
            pdf=b"binary storage test",
        )
        award.refresh_from_db()
        self.assertEqual(bytes(award.pdf), b"binary storage test")
        self.assertEqual(award.result.attempt.student, student)
