from collections import Counter

from .models import Result
from .services import DIRECTIONS, breakdown, leaders, usable_scores


def student_results(student):
    return Result.objects.filter(
        attempt__student=student,
        attempt__test__created_by__is_demo=student.is_demo,
        attempt__submitted_at__isnull=False,
    )


def teacher_results(teacher):
    return Result.objects.filter(
        attempt__test__created_by=teacher,
        attempt__student__is_demo=teacher.is_demo,
        attempt__submitted_at__isnull=False,
    ).select_related("attempt__student__profile", "attempt__test").only(
        "scores", "calculated_at", "attempt__test__title",
        "attempt__student__profile__first_name", "attempt__student__profile__last_name",
    )


def filtered_results(teacher, filters):
    results = teacher_results(teacher)
    if not filters.is_valid():
        return results.none()
    data = filters.cleaned_data
    if data["test"]:
        results = results.filter(attempt__test_id=data["test"])
    if data["date_from"]:
        results = results.filter(calculated_at__date__gte=data["date_from"])
    if data["date_to"]:
        results = results.filter(calculated_at__date__lte=data["date_to"])
    return results.order_by("-calculated_at", "-pk")


def leading_directions(result):
    return ", ".join(row["label"] for row in leaders(breakdown(result))) or "Нет данных"


def summarize(results, tests):
    # Read only the fields needed by the charts, without loading profiles or PDF files.
    students = set()
    counts = Counter()
    points = Counter()
    excluded = 0
    values = results.order_by().values_list("attempt__student_id", "attempt__test_id", "scores")
    for student_id, test_id, scores in values.iterator():
        students.add(student_id)
        counts[test_id] += 1
        if usable_scores(scores):
            points.update(scores)
        else:
            excluded += 1

    ranked = sorted((test for test in tests if counts[test.pk]), key=lambda t: (-counts[t.pk], t.pk))
    total = sum(points.values())
    directions = []
    stops = []
    cumulative = 0
    for key, (label, _) in DIRECTIONS.items():
        value = points[key]
        start = cumulative
        cumulative += value
        if total:
            stops.append(f"var(--{key}) {100 * start / total:.4f}% {100 * cumulative / total:.4f}%")
        directions.append({"key": key, "label": label, "value": value,
                           "percent": round(100 * value / total, 1) if total else 0})
    return {
        "attempts": sum(counts.values()), "students": len(students),
        "total": total, "excluded": excluded,
        "directions": directions, "gradient": ", ".join(stops),
        "by_test": [(test, counts[test.pk]) for test in ranked[:5]],
        "test_count": len(ranked),
    }
