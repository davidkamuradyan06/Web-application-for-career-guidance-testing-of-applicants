from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max, Q
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .access import teacher_only
from .forms import BankQuestionForm, TestForm
from .models import BankQuestion, Question, Test
from .revisions import conflict, current_revision, stale_draft
from .services import DIRECTIONS, copy_question, question_error, renumber_questions, valid_weight


def _available(user):
    return BankQuestion.objects.filter(
        Q(created_by=user) | Q(is_shared=True, created_by__is_active=True),
        is_archived=False, created_by__is_demo=user.is_demo,
    )


def _selected_ids(keys):
    ids = set()
    for key in keys:
        parts = key.split(":")
        # Old tabs submit just the id. They cannot match a versioned selection.
        if len(parts) > 2 or any(not p.isascii() or not p.isdecimal() or len(p) > 18 for p in parts):
            raise ValueError
        ids.add(int(parts[0]))
    return ids


def _add_questions(target, sources):
    prompts = {text.strip().casefold() for text in target.questions.values_list("prompt", flat=True)}
    last = target.questions.aggregate(last=Max("position"))["last"] or 0
    added = 0
    for source in sources:
        key = source.prompt.strip().casefold()
        if key not in prompts:
            added += 1
            copy_question(source, target, last + added)
            prompts.add(key)
    if added:
        target.mark_questions_changed()
    return added


@teacher_only
@require_http_methods(["GET", "POST"])
@transaction.atomic
def bank(request, pk=None):
    target = None
    if pk is not None:
        target = get_object_or_404(Test.objects.select_for_update(), pk=pk, created_by=request.user)
        if stale_draft(request, target):
            return conflict(request, review_url=reverse("edit_test", args=[target.pk]))
    archived = not target and request.GET.get("archive") == "1"
    items = (request.user.bank_questions.filter(is_archived=True)
             if archived else _available(request.user))
    items = items.order_by("-pk").prefetch_related("choices")
    form = TestForm(request.POST if request.method == "POST" else None)
    selected = set(request.POST.getlist("questions"))
    stale = False
    ids = set()
    if request.method == "POST":
        if archived:
            raise PermissionDenied
        try:
            ids = _selected_ids(selected)
        except ValueError:
            return HttpResponseBadRequest()
        if not selected:
            messages.error(request, "Выберите хотя бы один вопрос.")
        else:
            # Lock all selected originals before comparing revisions or creating a draft.
            sources = list(items.select_for_update(of=("self",)).filter(pk__in=ids))
            if {q.selection_key for q in sources} != selected or any(question_error(q) for q in sources):
                stale = True
                messages.error(request, "Вопрос изменился или недоступен. Ничего не добавлено. "
                               "Сверьте варианты и баллы, затем отметьте нужные вопросы заново.")
            elif target or form.is_valid():
                if not target:
                    target = form.save(commit=False)
                    target.created_by = request.user
                    target.save()
                added = _add_questions(target, sources)
                messages.success(request, f"Добавлено вопросов — {added}. Повторов пропущено — {len(sources) - added}.")
                return redirect("edit_test", target.pk)
    for item in items:
        item.changed = stale and item.pk in ids and item.selection_key not in selected
        for choice in item.choices.all():
            choice.direction_label = (DIRECTIONS[next(iter(choice.weights))][0]
                                      if valid_weight(choice.weights) else "Проверьте баллы")
    return render(request, "bank.html", {
        "items": items, "test": target, "archived": archived, "form": form,
        "selected": selected,
    }, status=409 if stale else 200)


@teacher_only
@require_http_methods(["GET", "POST"])
@transaction.atomic
def bank_editor(request, pk=None, source_id=None):
    item = None
    if pk is not None:
        item = get_object_or_404(BankQuestion.objects.select_for_update(), pk=pk, created_by=request.user)
        if item.is_archived:
            if request.method == "POST":
                return conflict(request, review_url=reverse("bank") + "?archive=1")
            raise Http404
    source = (get_object_or_404(Question, pk=source_id, test__created_by=request.user)
              if source_id is not None else None)
    form = BankQuestionForm(request.POST if request.method == "POST" else None, question=item or source)
    if request.method == "POST" and item and not current_revision(request, item):
        return conflict(request, saved=BankQuestionForm(question=item), submitted=form)
    if request.method == "POST" and form.is_valid():
        question = item or BankQuestion(created_by=request.user)
        if item:
            question.revision += 1
        for field in ("prompt", "topic", "is_shared"):
            setattr(question, field, form.cleaned_data[field])
        question.save()
        form.save_choices(question)
        messages.success(request, "Вопрос сохранён в банке.")
        if source:
            return redirect("edit_test", source.test_id)
        return redirect("bank")
    return render(request, "bank_editor.html", {"form": form, "item": item, "source": source})


@teacher_only
@require_POST
@transaction.atomic
def bank_status(request, pk):
    action = request.POST.get("action")
    if action not in ("archive", "restore"):
        return HttpResponseBadRequest()
    item = get_object_or_404(BankQuestion.objects.select_for_update(), pk=pk, created_by=request.user)
    if not current_revision(request, item):
        return conflict(request, review_url=reverse("bank") + ("?archive=1" if item.is_archived else ""))
    item.is_archived = action == "archive"
    item.revision += 1
    item.save(update_fields=["is_archived", "revision"])
    messages.success(request, "Вопрос в архиве." if item.is_archived else "Вопрос восстановлен.")
    return redirect("bank")


@teacher_only
@require_http_methods(["GET", "POST"])
@transaction.atomic
def remove_question(request, pk, question_id):
    test = get_object_or_404(Test.objects.select_for_update(), pk=pk, created_by=request.user)
    if stale_draft(request, test):
        return conflict(request, review_url=reverse("edit_test", args=[test.pk]))
    question = get_object_or_404(test.questions, pk=question_id)
    if request.method == "POST":
        question.delete()
        renumber_questions(test)
        test.mark_questions_changed()
        messages.success(request, "Вопрос удалён из черновика.")
        return redirect("edit_test", pk)
    return render(request, "remove_question.html", {"test": test, "question": question})


@teacher_only
@require_GET
def preview(request, pk):
    test = get_object_or_404(Test, pk=pk, created_by=request.user)
    return render(request, "preview.html", {"test": test, "questions": test.questions.prefetch_related("choices")})
