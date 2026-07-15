from __future__ import annotations

import uuid

from django.db import models


class EmailJob(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        DEAD = "dead", "Dead letter"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.EmailField()
    template = models.CharField(max_length=100)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=5)
    last_error = models.TextField(blank=True)
    celery_task_id = models.CharField(max_length=255, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=("status", "created_at"), name="email_job_status_created_idx"),
            models.Index(fields=("lease_expires_at",), name="email_job_lease_idx"),
        ]
        ordering = ("created_at",)

    def __str__(self) -> str:
        return f"{self.template} -> {self.recipient} ({self.status})"


class DeadLetter(models.Model):
    job = models.OneToOneField(EmailJob, on_delete=models.CASCADE, related_name="dead_letter")
    reason = models.TextField()
    payload_snapshot = models.JSONField(default=dict)
    failed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-failed_at",)

    def __str__(self) -> str:
        return f"Dead letter: {self.job_id}"
