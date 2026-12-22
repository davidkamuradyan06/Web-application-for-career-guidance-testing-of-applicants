from django.db import transaction
from django.http import Http404
from django.utils import timezone

from .models import Attempt, Result, Test

OPTION_COUNT = 4

DIRECTIONS = {
    "tech": ("Технологии", "Попробуй собрать простую метеостанцию или написать программу для обработки измерений."),
    "science": ("Исследования", "Сравни спутниковые снимки города за разные годы и изучи, как менялась застройка."),
    "design": ("Творчество", "Создай плакат или интерактивную карту с интересными местами своего района."),
    "people": ("Работа с людьми", "Организуй школьную экскурсию, собери команду и распредели задачи."),
}


def valid_weight(weights):
    if not isinstance(weights, dict) or len(weights) != 1:
        return False
    key, points = next(iter(weights.items()))
    return key in DIRECTIONS and type(points) is int and points == 1


def publication_error(test):
    questions = list(test.questions.prefetch_related("choices"))
    if not questions:
        return "Добавьте хотя бы один вопрос."
    for number, question in enumerate(questions, 1):
        choices = list(question.choices.all())
        texts = {option.text.strip().casefold() for option in choices}
        if len(choices) != OPTION_COUNT or len(texts) != OPTION_COUNT or "" in texts:
            return f"Вопрос {number}. Укажите четыре разных непустых варианта ответа."
        if any(not valid_weight(option.weights) for option in choices):
            return f"Вопрос {number}. Каждый вариант должен давать один балл по одному направлению."
    return ""


@transaction.atomic
def start_or_resume(student, test_id):
    try:
        test = Test.objects.select_for_update(of=("self",)).get(
            pk=test_id, created_by__is_demo=student.is_demo
        )
    except Test.DoesNotExist:
        raise Http404 from None
    if publication_error(test):
        raise Http404
    if test.is_published:
        attempt, _ = Attempt.objects.get_or_create(test=test, student=student, submitted_at=None)
    else:
        attempt = Attempt.objects.filter(test=test, student=student, submitted_at=None).first()
        if not attempt:
            raise Http404
    missing = test.questions.exclude(pk__in=attempt.answers.values("question_id")).first()
    return attempt.pk, (missing or test.questions.last()).position


def calculate_scores(weights):
    scores = dict.fromkeys(DIRECTIONS, 0)
    for weight in weights:
        if not valid_weight(weight):
            raise ValueError("Некорректные баллы в варианте ответа.")
        scores[next(iter(weight))] += 1
    return scores


def finish(attempt, submitted_at=None):
    scores = calculate_scores(attempt.answers.values_list("choice__weights", flat=True))
    attempt.submitted_at = submitted_at or timezone.now()
    attempt.save(update_fields=["submitted_at"])
    return Result.objects.create(attempt=attempt, scores=scores, calculated_at=attempt.submitted_at)


def breakdown(result):
    if not isinstance(result.scores, dict) or any(
        key not in DIRECTIONS or type(value) is not int or value < 0 for key, value in result.scores.items()
    ):
        return []
    total = sum(result.scores.values())
    if not total:
        return []
    rows = []
    for key, value in sorted(result.scores.items(), key=lambda item: -item[1]):
        label, tip = DIRECTIONS.get(key, (key, ""))
        rows.append({"label": label, "tip": tip, "points": value, "percent": round(100 * value / total)})
    return rows
