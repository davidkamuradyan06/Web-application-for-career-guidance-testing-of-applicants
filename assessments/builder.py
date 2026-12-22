from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .access import teacher_only
from .forms import BankQuestionForm, TestForm
from .models import BankQuestion, Question, Test
from .services import DIRECTIONS, copy_question, question_error, renumber_questions, valid_weight


def _draft(user, pk):
    test = get_object_or_404(Test.objects.select_for_update(), pk=pk, created_by=user)
    if test.locked:
        raise PermissionDenied
    return test


def _available(user):
    return BankQuestion.objects.filter(
        Q(created_by=user) | Q(is_shared=True, created_by__is_active=True),
        is_archived=False, created_by__is_demo=user.is_demo,
    )


@teacher_only
@require_http_methods(["GET", "POST"])
@transaction.atomic
def bank(request, pk=None):
    target = _draft(request.user, pk) if pk is not None else None
    archived = not target and request.GET.get("archive") == "1"
    items = (request.user.bank_questions.filter(is_archived=True)
             if archived else _available(request.user))
    items = items.order_by("-pk").prefetch_related("choices")
    form = TestForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if archived:
            raise PermissionDenied
        selected = request.POST.getlist("questions")
        if not selected:
            messages.error(request, "Выберите хотя бы один вопрос.")
        elif any(not key.isascii() or not key.isdecimal() or len(key) > 18 for key in selected):
            return HttpResponseBadRequest()
        elif target or form.is_valid():
            # Lock the templates until all four options are copied into this draft.
            sources = list(items.select_for_update(of=("self",)).filter(pk__in=selected))
            if len(sources) != len(set(selected)) or any(question_error(q) for q in sources):
                messages.error(request, "Один из вопросов изменён или недоступен. Обновите выбор.")
            else:
                if not target:
                    target = form.save(commit=False)
                    target.created_by = request.user
                    target.save()
                prompts = {text.strip().casefold() for text in target.questions.values_list("prompt", flat=True)}
                last = target.questions.aggregate(last=Max("position"))["last"] or 0
                added = 0
                for source in sources:
                    key = source.prompt.strip().casefold()
                    if key not in prompts:
                        added += 1
                        copy_question(source, target, last + added)
                        prompts.add(key)
                messages.success(request, f"Добавлено вопросов — {added}. Повторов пропущено — {len(sources) - added}.")
                return redirect("edit_test", target.pk)
    for item in items:
        for choice in item.choices.all():
            choice.direction_label = (DIRECTIONS[next(iter(choice.weights))][0]
                                      if valid_weight(choice.weights) else "Проверьте баллы")
    return render(request, "bank.html", {
        "items": items, "test": target, "archived": archived, "form": form,
        "selected": request.POST.getlist("questions"),
    })


@teacher_only
@require_http_methods(["GET", "POST"])
@transaction.atomic
def bank_editor(request, pk=None, source_id=None):
    item = None
    if pk is not None:
        item = get_object_or_404(BankQuestion.objects.select_for_update(), pk=pk,
                                 created_by=request.user, is_archived=False)
    source = (get_object_or_404(Question, pk=source_id, test__created_by=request.user)
              if source_id is not None else None)
    form = BankQuestionForm(request.POST if request.method == "POST" else None, question=item or source)
    if request.method == "POST" and form.is_valid():
        question = item or BankQuestion(created_by=request.user)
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
def bank_status(request, pk):
    action = request.POST.get("action")
    if action not in ("archive", "restore"):
        return HttpResponseBadRequest()
    item = get_object_or_404(BankQuestion, pk=pk, created_by=request.user)
    item.is_archived = action == "archive"
    item.save(update_fields=["is_archived"])
    messages.success(request, "Вопрос в архиве." if item.is_archived else "Вопрос восстановлен.")
    return redirect("bank")


@teacher_only
@require_http_methods(["GET", "POST"])
@transaction.atomic
def remove_question(request, pk, question_id):
    test = _draft(request.user, pk)
    question = get_object_or_404(test.questions, pk=question_id)
    if request.method == "POST":
        question.delete()
        renumber_questions(test)
        messages.success(request, "Вопрос удалён из черновика.")
        return redirect("edit_test", pk)
    return render(request, "remove_question.html", {"test": test, "question": question})


@teacher_only
@require_GET
def preview(request, pk):
    test = get_object_or_404(Test, pk=pk, created_by=request.user)
    return render(request, "preview.html", {"test": test, "questions": test.questions.prefetch_related("choices")})
