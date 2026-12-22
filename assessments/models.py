from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Test(models.Model):
    title = models.CharField(max_length=200)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="authored_tests"
    )
    is_published = models.BooleanField(default=False)
    is_archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(is_archived=True, is_published=True), name="archived_test_hidden"),
        ]

    @property
    def locked(self):
        return self.is_archived or self.is_published or self.attempts.exists()

    def mark_questions_changed(self):
        # Question writers hold a row lock on this test until their transaction ends.
        self.revision += 1
        self.save(update_fields=["revision"])

    def __str__(self):
        return self.title


class BankQuestion(models.Model):
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bank_questions")
    prompt = models.TextField()
    topic = models.CharField(max_length=100, blank=True)
    is_shared = models.BooleanField(default=False)
    is_archived = models.BooleanField(default=False)

    @property
    def selection_key(self):
        return f"{self.pk}:{self.revision}"

    def __str__(self):
        return self.prompt


class BankChoice(models.Model):
    question = models.ForeignKey(BankQuestion, on_delete=models.CASCADE, related_name="choices")
    text = models.CharField(max_length=400)
    position = models.PositiveSmallIntegerField()
    weights = models.JSONField()

    class Meta:
        ordering = ("position",)
        constraints = [
            models.UniqueConstraint(fields=["question", "position"], name="bank_choice_position_uniq"),
            models.CheckConstraint(condition=Q(position__range=(1, 4)), name="bank_choice_position_range"),
        ]


class Question(models.Model):
    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name="questions")
    prompt = models.TextField()
    position = models.PositiveIntegerField()

    class Meta:
        ordering = ("position",)
        constraints = [
            models.UniqueConstraint(fields=["test", "position"], name="question_test_position_uniq"),
            models.CheckConstraint(condition=Q(position__gte=1), name="question_position_positive"),
        ]

    def __str__(self):
        return self.prompt


class Choice(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="choices")
    text = models.CharField(max_length=400)
    position = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(4)])
    # Keys are stable interest codes. Values are points for the selected choice.
    weights = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ("position",)
        constraints = [
            models.UniqueConstraint(fields=["question", "position"], name="choice_question_position_uniq"),
            models.CheckConstraint(condition=Q(position__range=(1, 4)), name="choice_position_between_1_and_4"),
        ]

    def __str__(self):
        return self.text


class Attempt(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="attempts")
    test = models.ForeignKey(Test, on_delete=models.PROTECT, related_name="attempts")
    started_at = models.DateTimeField(default=timezone.now, editable=False)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["student", "test"],
                condition=Q(submitted_at__isnull=True),
                name="attempt_student_test_open_uniq",
            ),
        ]


class Answer(models.Model):
    attempt = models.ForeignKey(Attempt, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(Question, on_delete=models.PROTECT)
    choice = models.ForeignKey(Choice, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["attempt", "question"], name="answer_attempt_question_uniq"),
        ]

    def clean(self):
        super().clean()
        if self.question_id is not None:
            if self.attempt_id is not None and self.question.test_id != self.attempt.test_id:
                raise ValidationError({"question": "Вопрос не относится к выбранному тесту."})
            if self.choice_id is not None and self.choice.question_id != self.question_id:
                raise ValidationError({"choice": "Вариант не относится к выбранному вопросу."})


class Result(models.Model):
    attempt = models.OneToOneField(Attempt, on_delete=models.CASCADE, related_name="result")
    scores = models.JSONField(default=dict, blank=True)
    calculated_at = models.DateTimeField(default=timezone.now, editable=False)
