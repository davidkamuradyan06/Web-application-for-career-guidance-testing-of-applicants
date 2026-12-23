from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max
from django.http import FileResponse, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from accounts.models import User
from awards.models import Award
from awards.services import try_issue_certificate
from .access import student_only, teacher_only
from .forms import QuestionForm, ReportFilters, TestForm
from .models import Answer, Attempt, Question, Test
from .reports import filtered_results, leading_directions, student_results, summarize, teacher_results
from .revisions import conflict, current_revision, stale_draft
from .services import (
    InconsistentAttempt, breakdown, copy_question, finish, leaders, publication_error,
    renumber_questions, start_or_resume,
)


def catalog(demo):
    return Test.objects.filter(is_published=True, created_by__is_demo=demo).annotate(
        size=Count("questions")
    ).filter(size__gt=0).order_by("pk")


def home(request):
    demo = request.user.is_demo if request.user.is_authenticated else settings.DEBUG
    return render(request, "home.html", {"tests": catalog(demo)[:3]})


@student_only
@never_cache
def student(request):
    attempts = request.user.attempts.filter(submitted_at=None, test__created_by__is_demo=request.user.is_demo)
    results = student_results(request.user)
    awards = Award.objects.filter(result__in=results).select_related(
        "result__attempt__test").defer("pdf").order_by("-issued_at")
    return render(request, "student.html", {
        "tests": catalog(request.user.is_demo), "awards": awards,
        "results": results.select_related("attempt__test").order_by("-calculated_at", "-pk"),
        "started": list(attempts.values_list("test_id", flat=True)),
        "hidden_attempts": attempts.filter(test__is_published=False).select_related("test"),
    })


@student_only
@require_POST
def start(request, pk):
    return redirect("take", *start_or_resume(request.user, pk))


@student_only
@never_cache
@transaction.atomic
def take(request, pk, position):
    attempts = Attempt.objects.filter(student=request.user, test__created_by__is_demo=request.user.is_demo)
    if request.method == "POST":
        attempts = attempts.select_for_update(of=("self",))
    else:
        attempts = attempts.select_related("result")
    attempt = get_object_or_404(attempts, pk=pk)
    # On POST read the result only after acquiring the lock on the attempt.
    saved = getattr(attempt, "result", None)
    if bool(attempt.submitted_at) != bool(saved):
        return render(request, "take.html", {"test": attempt.test, "state_error": True}, status=409)
    if saved:
        return redirect("result", saved.pk)
    positions = list(attempt.test.questions.values_list("position", flat=True))
    question = get_object_or_404(Question, test=attempt.test, position=position)
    index = positions.index(position)
    answer = attempt.answers.filter(question=question).first()
    context = {"test": attempt.test, "question": question, "current": index + 1,
               "total": len(positions), "selected": answer.choice_id if answer else None}
    if request.method == "POST":
        choice_id = request.POST.get("choice")
        choice = next((item for item in question.choices.all() if str(item.pk) == choice_id), None)
        if choice and (not answer or choice.pk != answer.choice_id):
            if answer and request.POST.get("seen_choice") != str(answer.choice_id):
                return render(request, "take.html", {**context, "conflicting_choice": choice.text}, status=409)
            Answer.objects.update_or_create(attempt=attempt, question=question, defaults={"choice": choice})
        if "previous" in request.POST and index:
            return redirect("take", pk, positions[index - 1])
        if not choice:
            context["error"] = "Выбери один из вариантов ответа."
        elif index + 1 < len(positions):
            return redirect("take", pk, positions[index + 1])
        else:
            missing = attempt.test.questions.exclude(pk__in=attempt.answers.values("question_id")).first()
            if missing:
                return redirect("take", pk, missing.position)
            try:
                item = finish(attempt)
            except InconsistentAttempt:
                messages.error(request, "Проверьте тест с преподавателем. Ответы сохранены.")
                return redirect("student")
            transaction.on_commit(lambda: try_issue_certificate(item), robust=True)
            return redirect("result", item.pk)
    return render(request, "take.html", context)


@login_required
@never_cache
def result(request, pk):
    if request.user.role == User.Role.TEACHER:
        results = teacher_results(request.user)
    elif request.user.role == User.Role.STUDENT:
        results = student_results(request.user).select_related("attempt__test")
    else:
        raise PermissionDenied
    item = get_object_or_404(results, pk=pk)
    rows = breakdown(item)
    return render(request, "result.html", {"result": item, "rows": rows, "leaders": leaders(rows),
                                           "certificate": item.awards.filter(kind=Award.Kind.CERTIFICATE).defer("pdf").first()})


@student_only
@require_POST
def retry_certificate(request, pk):
    item = get_object_or_404(student_results(request.user), pk=pk)
    if not try_issue_certificate(item):
        messages.error(request, "Пока не удалось создать сертификат. Попробуй позже.")
    return redirect("result", item.pk)


@student_only
def download(request, serial):
    award = get_object_or_404(Award, serial=serial, result__in=student_results(request.user))
    response = HttpResponse(bytes(award.pdf), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{award.kind}-{serial}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response


@teacher_only
@require_GET
@never_cache
def teacher(request):
    tests = request.user.authored_tests.annotate(size=Count("questions")).order_by("-created_at", "-pk")
    archived = request.GET.get("archive") == "1"
    filters = ReportFilters(request.GET, tests)
    results = filtered_results(request.user, filters)
    page = Paginator(results, 10).get_page(request.GET.get("page"))
    for item in page.object_list:
        item.directions = leading_directions(item)
    return render(request, "teacher.html", {
        "tests": [test for test in tests if test.is_archived == archived], "archived": archived,
        "filters": filters, "page": page, "results": page.object_list,
        "summary": summarize(results, tests), "zone": timezone.get_current_timezone_name(),
    })


@teacher_only
@require_GET
@never_cache
def export_results(request):
    from .exports import results_workbook

    filters = ReportFilters(request.GET, request.user.authored_tests.only("title"))
    if not filters.is_valid():
        return HttpResponseBadRequest("Проверьте выбранный тест и даты.", content_type="text/plain; charset=utf-8")
    output = results_workbook(filtered_results(request.user, filters))
    return FileResponse(output, as_attachment=True, filename="proftest-results.xlsx",
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@teacher_only
@transaction.atomic
def edit_test(request, pk=None):
    test = (get_object_or_404(Test.objects.select_for_update(), pk=pk, created_by=request.user)
            if pk is not None else None)
    locked = test and test.locked
    form = TestForm(request.POST or None, instance=test)
    if request.method == "POST":
        action = request.POST.get("action")
        if test and not current_revision(request, test):
            if locked and "revision" not in request.POST:
                raise PermissionDenied
            if "title" in request.POST:
                return conflict(request, saved=TestForm(instance=test), submitted=form)
            return conflict(request)
        if test and test.is_archived and action not in ("archive", "restore", "copy"):
            raise PermissionDenied
        if test and action in ("archive", "restore"):
            archive = action == "archive"
            if test.is_archived != archive:
                test.is_archived = archive
                test.is_published = False
                test.revision += 1
                test.save(update_fields=["is_archived", "is_published", "revision"])
            messages.success(request, "Тест в архиве." if archive else "Тест восстановлен без публикации.")
            return redirect("teacher")
        if test and action == "publish":
            error = publication_error(test)
            if error:
                messages.error(request, error)
                if "title" in request.POST and not locked:
                    return render(request, "edit_test.html", {"test": test, "locked": locked, "form": form})
                return redirect("edit_test", test.pk)
        if test and (action == "unpublish" or (action == "publish" and "title" not in request.POST)):
            publish = action == "publish"
            if publish != test.is_published:
                test.is_published = publish
                test.revision += 1
                test.save(update_fields=["is_published", "revision"])
            return redirect("edit_test", test.pk)
        if test and action == "copy":
            draft = Test.objects.create(title=test.title[:190] + " (копия)", description=test.description,
                                        created_by=request.user)
            for q in test.questions.prefetch_related("choices"):
                copy_question(q, draft, q.position)
            return redirect("edit_test", draft.pk)
        if locked:
            raise PermissionDenied
        if form.is_valid():
            if test and "order" in request.POST and not renumber_questions(test, request.POST.getlist("order")):
                return HttpResponseBadRequest("Список вопросов изменился. Обновите страницу.")
            test = form.save(commit=False)
            test.created_by = request.user
            test.is_published = bool(test.pk and action == "publish")
            if test.pk:
                test.revision += 1
            test.save()
            messages.success(request, "Тест опубликован." if test.is_published else "Черновик сохранён.")
            return redirect("edit_test", test.pk)
    return render(request, "edit_test.html", {"test": test, "locked": locked, "form": form})


@teacher_only
@transaction.atomic
def edit_question(request, pk, question_id=None):
    test = get_object_or_404(Test.objects.select_for_update(), pk=pk, created_by=request.user)
    if stale_draft(request, test):
        current = test.questions.filter(pk=question_id).first() if question_id else None
        can_review = not test.locked and (current or question_id is None)
        return conflict(request, saved=QuestionForm(question=current), submitted=QuestionForm(request.POST),
                        review_url=request.path if can_review else reverse("edit_test", args=[pk]))
    question = get_object_or_404(test.questions, pk=question_id) if question_id is not None else None
    form = QuestionForm(request.POST or None, question=question)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if not question:
            last = test.questions.aggregate(last=Max("position"))["last"] or 0
            question = Question(test=test, position=last + 1)
        question.prompt = data["prompt"]
        question.save()
        form.save_choices(question)
        test.mark_questions_changed()
        return redirect("edit_test", pk)
    return render(request, "form.html", {"form": form, "test": test,
                                         "title": "Редактировать вопрос" if question else "Новый вопрос"})
