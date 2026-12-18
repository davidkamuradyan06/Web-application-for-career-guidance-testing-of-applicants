from collections import Counter

from django.utils import timezone

from awards.services import issue_document
from .models import Result

DIRECTIONS = {
    "tech": ("Технологии", "Попробуй собрать простую метеостанцию или написать программу для обработки измерений."),
    "science": ("Исследования", "Сравни спутниковые снимки города за разные годы и изучи, как менялась застройка."),
    "design": ("Творчество", "Создай плакат или интерактивную карту с интересными местами своего района."),
    "people": ("Работа с людьми", "Организуй школьную экскурсию, собери команду и распредели задачи."),
}


def finish(attempt, submitted_at=None):
    # Called inside the same transaction as the last answer.
    scores = Counter(dict.fromkeys(DIRECTIONS, 0))
    for answer in attempt.answers.select_related("choice"):
        scores.update(answer.choice.weights)
    attempt.submitted_at = submitted_at or timezone.now()
    attempt.save(update_fields=["submitted_at"])
    result = Result.objects.create(attempt=attempt, scores=dict(scores), calculated_at=attempt.submitted_at)
    issue_document(result)
    return result


def breakdown(result):
    total = sum(result.scores.values()) or 1
    rows = []
    for key, value in sorted(result.scores.items(), key=lambda item: -item[1]):
        label, tip = DIRECTIONS.get(key, (key, ""))
        rows.append({"label": label, "tip": tip, "points": value, "percent": round(100 * value / total)})
    return rows
