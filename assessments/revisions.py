"""Compare browser form revisions while the caller holds the corresponding row lock."""

from django import forms
from django.core.exceptions import PermissionDenied
from django.shortcuts import render


def current_revision(request, obj):
    return request.POST.get("revision") == str(obj.revision)


def stale_draft(request, test):
    """Show a conflict to a teacher who opened a draft before it was locked."""
    stale = request.method == "POST" and not current_revision(request, test)
    if test.locked and not (stale and "revision" in request.POST):
        raise PermissionDenied
    return stale


def _display(field):
    value = field.value()
    if isinstance(field.field, forms.ChoiceField):
        return dict(field.field.choices).get(value, value)
    if isinstance(field.field, forms.BooleanField):
        return "Да" if value else "Нет"
    return value or "—"


def conflict(request, *, saved=None, submitted=None, review_url=None):
    differences = []
    if saved is not None and submitted is not None:
        for field in saved:
            before, proposed = _display(field), _display(submitted[field.name])
            if before != proposed:
                differences.append((field.label, before, proposed))
    return render(request, "conflict.html", {
        "differences": differences, "review_url": review_url or request.path,
    }, status=409)
