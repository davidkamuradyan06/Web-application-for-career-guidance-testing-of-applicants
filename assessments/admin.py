from django.contrib import admin

from .models import Answer, Attempt, Choice, Question, Result, Test


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ChoiceInline(admin.StackedInline):
    model = Choice
    extra = 0
    can_delete = False
    readonly_fields = ("position", "text", "weights")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Question)
class QuestionAdmin(ReadOnlyAdmin):
    list_display = ("prompt", "test", "position")
    list_filter = ("test",)
    inlines = [ChoiceInline]


@admin.register(Test)
class TestAdmin(ReadOnlyAdmin):
    list_display = ("title", "created_by", "is_published", "created_at")
    list_filter = ("is_published",)
    search_fields = ("title",)


@admin.register(Attempt)
class AttemptAdmin(ReadOnlyAdmin):
    list_display = ("student", "test", "started_at", "submitted_at")


@admin.register(Result)
class ResultAdmin(ReadOnlyAdmin):
    list_display = ("attempt", "calculated_at", "scores")


@admin.register(Answer)
class AnswerAdmin(ReadOnlyAdmin):
    list_display = ("attempt", "question", "choice")
