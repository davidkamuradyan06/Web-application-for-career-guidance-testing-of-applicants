from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Max, Q, TextField, Value
from django.db.models.functions import Collate, Concat, Lower
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .access import teacher_only
from .forms import BankQuestionForm, TestForm
from .models import BankQuestion, Question, Test
from .revisions import conflict, current_revision, stale_draft
from .services import DIRECTIONS, copy_question, plan_import, question_error, renumber_questions, valid_weight

BANK_PAGE_SIZE = 25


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


def _save_selection(request, target, form, additions, skipped):
    if not target:
        target = form.save(commit=False)
        target.created_by = request.user
        target.save()
    if additions:
        last = target.questions.aggregate(last=Max("position"))["last"] or 0
        for position, source in enumerate(additions, last + 1):
            copy_question(source, target, position)
        target.mark_questions_changed()
    messages.success(request, f"Добавлено вопросов — {len(additions)}. Повторов пропущено — {skipped}.")
    return redirect("edit_test", target.pk)


def _selected_sources(items, selected, browsing):
    # Browsing only carries keys forward. Copying locks and checks the full set,
    # including questions outside the current filter and page.
    sources = items.filter(pk__in=_selected_ids(selected))
    if browsing:
        sources = sources.only("pk", "revision")
    else:
        sources = sources.select_for_update(of=("self",)).prefetch_related("choices")
    sources = list(sources)
    changed = {
        q.pk for q in sources
        if q.selection_key not in selected or (not browsing and question_error(q))
    }
    return sources, changed


def _bank_page(request, items, selected, conflicts, blocked):
    params = request.POST if request.method == "POST" else request.GET
    query = params.get("q", "").strip()
    scope = params.get("scope", "")
    number = params.get("browse", params.get("page"))
    if blocked:
        # Open the newest conflict without changing the order on subsequent pages.
        query, scope, number = "", "", 1
        if conflicts:
            number += items.filter(pk__gt=max(conflicts)).count() // BANK_PAGE_SIZE
    if scope == "mine":
        items = items.filter(created_by=request.user)
    elif scope == "shared":
        items = items.filter(is_shared=True)
    elif scope == "selected":
        items = items.filter(pk__in=_selected_ids(selected))
    if query:
        # The test cluster's C locale does not fold Cyrillic letters by default.
        text = Concat("prompt", Value(" "), "topic", output_field=TextField())
        items = items.alias(search_text=Lower(Collate(text, "und-x-icu"))).filter(
            search_text__contains=query.lower()
        )
    page = Paginator(items.prefetch_related("choices"), BANK_PAGE_SIZE).get_page(number)
    return page, query, scope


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
    items = items.order_by("-pk")
    browsing = "browse" in request.POST
    if browsing:
        form = TestForm(initial={"title": request.POST.get("title", "")})
    else:
        form = TestForm(request.POST if request.method == "POST" else None)
    selected = set(request.POST.getlist("questions"))
    blocked = False
    changed = set()
    duplicates = set()
    if request.method == "POST":
        if archived:
            raise PermissionDenied
        if not selected and not browsing:
            messages.error(request, "Выберите хотя бы один вопрос.")
        elif selected:
            try:
                sources, changed = _selected_sources(items, selected, browsing)
            except ValueError:
                return HttpResponseBadRequest()
            current = {q.selection_key for q in sources if q.pk not in changed}
            if current != selected:
                blocked = True
                selected = current
                messages.error(request, "Вопрос изменился или недоступен. Ничего не добавлено. "
                               "Сверьте варианты и баллы, затем отметьте нужные вопросы заново.")
            elif not browsing and (target or form.is_valid()):
                additions, duplicates = plan_import(target, sources)
                if not duplicates:
                    return _save_selection(request, target, form, additions, len(sources) - len(additions))
                blocked = True
                messages.error(request, "При одинаковой формулировке различаются варианты ответов или баллы. "
                               "Ничего не добавлено. Сверьте отмеченные вопросы и оставьте одну версию.")
    page, query, scope = _bank_page(request, items, selected, changed | duplicates, blocked)
    visible = page.object_list
    for item in visible:
        item.changed = item.pk in changed
        item.duplicate = item.pk in duplicates
        for choice in item.choices.all():
            choice.direction_label = (DIRECTIONS[next(iter(choice.weights))][0]
                                      if valid_weight(choice.weights) else "Проверьте баллы")
    return render(request, "bank.html", {
        "items": visible, "test": target, "archived": archived, "form": form,
        "page": page, "query": query, "scope": scope, "selected": selected,
        "server_search": page.has_other_pages() or bool(query or scope),
        "other_pages": sorted(selected.difference(item.selection_key for item in visible)),
    }, status=409 if blocked else 200)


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
