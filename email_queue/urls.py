from django.urls import path

from . import views

urlpatterns = [
    path("", views.create_job, name="create-email-job"),
    path("<uuid:job_id>/", views.job_detail, name="email-job-detail"),
]
