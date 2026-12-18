from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Max
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import User
from awards.models import Award
from .forms import QuestionForm, TestForm
from .models import Answer, Attempt, Choice, Question, Result, Test
from .services import breakdown, finish


def role_required(role):
    def decorate(view):
        @login_required
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.user.role != role:
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapper
    return decorate


student_only = role_required(User.Role.STUDENT)
teacher_only = role_required(User.Role.TEACHER)


def catalog(demo):
    return Test.objects.filter(is_published=True, created_by__is_demo=demo).annotate(
        size=Count("questions")
    ).filter(size__gt=0).order_by("pk")


def home(request):
    demo = request.user.is_demo if request.user.is_authenticated else settings.DEBUG
    return render(request, "home.html", {"tests": catalog(demo)[:3]})


@student_only
def student(request):
    attempts = request.user.attempts.select_related("test")
    results = Result.objects.filter(attempt__student=request.user).select_related("attempt__test").order_by("-calculated_at")
    awards = Award.objects.filter(result__attempt__student=request.user).select_related(
        "result__attempt__test").defer("pdf").order_by("-issued_at")
    return render(request, "student.html", {
        "tests": catalog(request.user.is_demo), "results": results, "awards": awards,
        "started": list(attempts.filter(submitted_at=None).values_list("test_id", flat=True)),
    })


@student_only
@require_POST
@transaction.atomic
def start(request, pk):
    test = get_object_or_404(Test.objects.select_for_update(), pk=pk,
                             is_published=True, created_by__is_demo=request.user.is_demo)
    if not test.questions.exists() or test.questions.annotate(size=Count("choices")).exclude(size=4).exists():
        raise Http404
    attempt, _ = Attempt.objects.get_or_create(test=test, student=request.user, submitted_at=None)
    next_question = test.questions.exclude(pk__in=attempt.answers.values("question_id")).first()
    return redirect("take", attempt.pk, next_question.position if next_question else 1)


@student_only
@transaction.atomic
def take(request, pk, position):
    attempt = get_object_or_404(Attempt.objects.select_for_update(), pk=pk, student=request.user)
    if attempt.submitted_at:
        return redirect("result", attempt.result.pk)
    questions = list(attempt.test.questions.all())
    question = get_object_or_404(Question, test=attempt.test, position=position)
    index = questions.index(question)
    answer = attempt.answers.filter(question=question).first()
    error = ""
    if request.method == "POST":
        choice_id = request.POST.get("choice")
        choice = next((item for item in question.choices.all() if str(item.pk) == choice_id), None)
        if choice:
            Answer.objects.update_or_create(attempt=attempt, question=question, defaults={"choice": choice})
        if "previous" in request.POST and index:
            return redirect("take", pk, questions[index - 1].position)
        if not choice:
            error = "Выбери один из вариантов ответа."
        elif index + 1 < len(questions):
            return redirect("take", pk, questions[index + 1].position)
        else:
            missing = attempt.test.questions.exclude(pk__in=attempt.answers.values("question_id")).first()
            if missing:
                return redirect("take", pk, missing.position)
            return redirect("result", finish(attempt).pk)
    return render(request, "take.html", {"test": attempt.test, "question": question, "current": index + 1,
                                        "total": len(questions), "selected": answer.choice_id if answer else None,
                                        "error": error})


@login_required
def result(request, pk):
    results = Result.objects.select_related("attempt__test", "attempt__student__profile")
    if request.user.role == User.Role.TEACHER:
        results = results.filter(attempt__test__created_by=request.user)
    else:
        results = results.filter(attempt__student=request.user)
    item = get_object_or_404(results, pk=pk)
    rows = breakdown(item)
    leaders = [row for row in rows if row["points"] == rows[0]["points"]]
    return render(request, "result.html", {"result": item, "rows": rows, "leaders": leaders,
                                           "certificate": item.awards.filter(kind="certificate").first()})


@student_only
def download(request, serial):
    award = get_object_or_404(Award, serial=serial, result__attempt__student=request.user)
    response = HttpResponse(bytes(award.pdf), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{award.kind}-{serial}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response


@teacher_only
def teacher(request):
    tests = request.user.authored_tests.annotate(size=Count("questions")).order_by("-created_at")
    results = Result.objects.filter(attempt__test__created_by=request.user).select_related(
        "attempt__student__profile", "attempt__test").order_by("-calculated_at")
    return render(request, "teacher.html", {"tests": tests, "results": results})


@teacher_only
@transaction.atomic
def edit_test(request, pk=None):
    test = get_object_or_404(Test.objects.select_for_update(), pk=pk, created_by=request.user) if pk else None
    locked = test and (test.is_published or test.attempts.exists())
    form = TestForm(request.POST or None, instance=test)
    if request.method == "POST":
        action = request.POST.get("action")
        if test and action == "toggle":
            questions = test.questions.annotate(size=Count("choices"))
            if not test.is_published and (not questions.exists() or questions.exclude(size=4).exists()):
                messages.error(request, "Добавьте хотя бы один вопрос с четырьмя вариантами.")
            else:
                test.is_published = not test.is_published
                test.save(update_fields=["is_published"])
            return redirect("edit_test", test.pk)
        if test and action == "copy":
            draft = Test.objects.create(title=test.title[:190] + " (копия)", description=test.description,
                                        created_by=request.user)
            for q in test.questions.prefetch_related("choices"):
                new = Question.objects.create(test=draft, prompt=q.prompt, position=q.position)
                for option in q.choices.all():
                    Choice.objects.create(question=new, text=option.text, position=option.position, weights=option.weights)
            return redirect("edit_test", draft.pk)
        if locked:
            raise PermissionDenied
        if form.is_valid():
            test = form.save(commit=False)
            test.created_by = request.user
            test.save()
            messages.success(request, "Черновик сохранён.")
            return redirect("edit_test", test.pk)
    return render(request, "edit_test.html", {"test": test, "locked": locked, "form": form})


@teacher_only
@transaction.atomic
def edit_question(request, pk, question_id=None):
    test = get_object_or_404(Test.objects.select_for_update(), pk=pk, created_by=request.user)
    if test.is_published or test.attempts.exists():
        raise PermissionDenied
    question = get_object_or_404(test.questions, pk=question_id) if question_id else None
    form = QuestionForm(request.POST or None, question=question)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if not question:
            last = test.questions.aggregate(last=Max("position"))["last"] or 0
            question = Question(test=test, position=last + 1)
        question.prompt = data["prompt"]
        question.save()
        for i in range(1, 5):
            Choice.objects.update_or_create(question=question, position=i, defaults={
                "text": data[f"text{i}"], "weights": {data[f"key{i}"]: 1},
            })
        return redirect("edit_test", pk)
    return render(request, "form.html", {"form": form, "test": test,
                                         "title": "Редактировать вопрос" if question else "Новый вопрос"})
