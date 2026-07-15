from __future__ import annotations

import json

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import EmailJob
from .services import enqueue_email


@csrf_exempt
@require_http_methods(["POST"])
def create_job(request: HttpRequest) -> JsonResponse:
    try:
        body = json.loads(request.body or b"{}")
        recipient = body["recipient"]
        template = body["template"]
        payload = body.get("payload", {})
        max_attempts = body.get("max_attempts")
        if not isinstance(payload, dict):
            raise ValueError("payload must be a JSON object")
        if max_attempts is not None and (not isinstance(max_attempts, int) or max_attempts < 1):
            raise ValueError("max_attempts must be a positive integer")
        job = EmailJob(
            recipient=recipient,
            template=template,
            payload=payload,
            max_attempts=max_attempts or settings.EMAIL_MAX_ATTEMPTS,
        )
        job.full_clean(exclude=("id", "status", "attempt_count", "celery_task_id"))
    except (KeyError, TypeError, ValueError, ValidationError, json.JSONDecodeError) as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    job = enqueue_email(
        recipient=recipient,
        template=template,
        payload=payload,
        max_attempts=max_attempts,
    )
    return JsonResponse(
        {"id": str(job.pk), "status": job.status, "celery_task_id": job.celery_task_id},
        status=202,
    )


@require_http_methods(["GET"])
def job_detail(_request: HttpRequest, job_id) -> JsonResponse:
    try:
        job = EmailJob.objects.get(pk=job_id)
    except EmailJob.DoesNotExist:
        return JsonResponse({"detail": "Job not found."}, status=404)
    data = {
        "id": str(job.pk),
        "recipient": job.recipient,
        "template": job.template,
        "status": job.status,
        "attempt_count": job.attempt_count,
        "max_attempts": job.max_attempts,
        "last_error": job.last_error,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
        "sent_at": job.sent_at.isoformat() if job.sent_at else None,
    }
    return JsonResponse(data)
