from django.contrib import admin

from .models import DeadLetter, EmailJob


@admin.register(EmailJob)
class EmailJobAdmin(admin.ModelAdmin):
    list_display = ("id", "recipient", "template", "status", "attempt_count", "created_at")
    list_filter = ("status", "template")
    search_fields = ("id", "recipient", "celery_task_id")
    readonly_fields = ("id", "created_at", "updated_at", "sent_at")
    show_full_result_count = False
    list_per_page = 100


@admin.register(DeadLetter)
class DeadLetterAdmin(admin.ModelAdmin):
    list_display = ("job", "failed_at")
    search_fields = ("job__id", "job__recipient")
    readonly_fields = ("job", "reason", "payload_snapshot", "failed_at")
