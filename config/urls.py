from django.contrib import admin
from django.urls import path
from django.contrib.auth.views import LogoutView
from django.views.generic import TemplateView

from accounts import views as accounts
from assessments import builder, views

urlpatterns = [
    path("", views.home, name="home"),
    path("assistant/", TemplateView.as_view(template_name="assistant.html"), name="assistant"),
    path("demo/<str:role>/", accounts.demo, name="demo"),
    path("logout/", LogoutView.as_view(next_page="home"), name="logout"),
    path("dashboard/", accounts.dashboard, name="dashboard"),
    path("profile/", accounts.profile, name="profile"),
    path("student/", views.student, name="student"),
    path("tests/<int:pk>/start/", views.start, name="start"),
    path("attempts/<int:pk>/<int:position>/", views.take, name="take"),
    path("results/<int:pk>/", views.result, name="result"),
    path("results/<int:pk>/certificate/", views.retry_certificate, name="retry_certificate"),
    path("awards/<uuid:serial>/", views.download, name="download"),
    path("teacher/", views.teacher, name="teacher"),
    path("teacher/results.xlsx", views.export_results, name="export_results"),
    path("teacher/create/", views.edit_test, name="create_test"),
    path("teacher/bank/", builder.bank, name="bank"),
    path("teacher/bank/new/", builder.bank_editor, name="bank_create"),
    path("teacher/bank/from/<int:source_id>/", builder.bank_editor, name="bank_save"),
    path("teacher/bank/<int:pk>/", builder.bank_editor, name="bank_edit"),
    path("teacher/bank/<int:pk>/status/", builder.bank_status, name="bank_status"),
    path("teacher/<int:pk>/bank/", builder.bank, name="add_from_bank"),
    path("teacher/<int:pk>/preview/", builder.preview, name="preview"),
    path("teacher/<int:pk>/<int:question_id>/remove/", builder.remove_question, name="remove_question"),
    path("teacher/<int:pk>/", views.edit_test, name="edit_test"),
    path("teacher/<int:pk>/add/", views.edit_question, name="add_question"),
    path("teacher/<int:pk>/<int:question_id>/", views.edit_question, name="edit_question"),
    path("admin/", admin.site.urls),
]
urlpatterns += [
    path(f"{mode}/", accounts.access, {"mode": mode}, name=mode)
    for mode in ("login", "register", "reset", "verify")
]
