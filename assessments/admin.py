from django.contrib import admin

from .models import Answer, Attempt, Choice, Question, Result, Test


class ChoiceInline(admin.StackedInline):
    model = Choice
    extra = 4
    max_num = 4
    min_num = 4


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("prompt", "test", "position")
    list_filter = ("test",)
    inlines = [ChoiceInline]


@admin.register(Test)
class TestAdmin(admin.ModelAdmin):
    list_display = ("title", "created_by", "is_published", "created_at")
    list_filter = ("is_published",)
    search_fields = ("title",)
    readonly_fields = ("is_published",)


@admin.register(Attempt)
class AttemptAdmin(admin.ModelAdmin):
    list_display = ("student", "test", "started_at", "submitted_at")


@admin.register(Result)
class ResultAdmin(admin.ModelAdmin):
    list_display = ("attempt", "calculated_at", "scores")


@admin.register(Answer)
class AnswerAdmin(admin.ModelAdmin):
    list_display = ("attempt", "question", "choice")
