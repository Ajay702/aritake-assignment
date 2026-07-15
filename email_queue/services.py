from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from kombu.exceptions import KombuError
from redis.exceptions import RedisError

from .models import DeadLetter, EmailJob
from .provider import EmailProvider, PermanentProviderError, TemporaryProviderError
from .rate_limiter import SlidingWindowRateLimiter

logger = logging.getLogger(__name__)


class OutcomeKind(StrEnum):
    SENT = "sent"
    ALREADY_FINAL = "already_final"
    THROTTLED = "throttled"
    BUSY = "busy"
    RETRY = "retry"
    DEAD = "dead"


@dataclass(frozen=True)
class DeliveryOutcome:
    kind: OutcomeKind
    retry_after_seconds: float = 0


def create_email_job(
    *, recipient: str, template: str, payload: dict, max_attempts: int | None = None
) -> EmailJob:
    return EmailJob.objects.create(
        recipient=recipient,
        template=template,
        payload=payload,
        max_attempts=max_attempts or settings.EMAIL_MAX_ATTEMPTS,
    )


def enqueue_email(
    *,
    recipient: str,
    template: str,
    payload: dict,
    max_attempts: int | None = None,
    dispatch: bool = True,
) -> EmailJob:
    with transaction.atomic():
        job = create_email_job(
            recipient=recipient,
            template=template,
            payload=payload,
            max_attempts=max_attempts,
        )
        if dispatch:
            transaction.on_commit(lambda: _publish_email_job(job))
    return job


def _publish_email_job(job: EmailJob) -> bool:
    """Publish an already-durable job; leave task ID empty on broker failure."""

    from .tasks import deliver_email

    try:
        result = deliver_email.apply_async(args=(str(job.pk),))
    except (KombuError, OSError, RedisError) as exc:
        logger.warning("email job persisted but broker publish failed job_id=%s: %s", job.pk, exc)
        return False
    EmailJob.objects.filter(pk=job.pk, status=EmailJob.Status.PENDING).update(
        celery_task_id=result.id
    )
    job.celery_task_id = result.id
    return True


def recover_unpublished_jobs(*, batch_size: int = 500) -> int:
    """Outbox recovery for jobs committed while the Redis broker was down."""

    job_ids = list(
        EmailJob.objects.filter(status=EmailJob.Status.PENDING, celery_task_id="")
        .order_by("created_at")
        .values_list("pk", flat=True)[:batch_size]
    )
    published = 0
    for job in EmailJob.objects.filter(pk__in=job_ids):
        published += int(_publish_email_job(job))
    return published


def _retry_delay(attempt_count: int) -> float:
    return min(
        settings.EMAIL_RETRY_BASE_SECONDS * (2 ** max(0, attempt_count - 1)),
        settings.EMAIL_RETRY_MAX_SECONDS,
    )


def _mark_dead(job: EmailJob, reason: str) -> None:
    job.status = EmailJob.Status.DEAD
    job.last_error = reason
    job.lease_expires_at = None
    job.save(update_fields=("status", "last_error", "lease_expires_at", "updated_at"))
    DeadLetter.objects.update_or_create(
        job=job,
        defaults={
            "reason": reason,
            "payload_snapshot": {
                "recipient": job.recipient,
                "template": job.template,
                "payload": job.payload,
                "attempt_count": job.attempt_count,
            },
        },
    )


def _record_temporary_failure(job_id: str, reason: str) -> DeliveryOutcome:
    with transaction.atomic():
        locked_job = EmailJob.objects.select_for_update().get(pk=job_id)
        if locked_job.attempt_count >= locked_job.max_attempts:
            _mark_dead(locked_job, reason)
            return DeliveryOutcome(OutcomeKind.DEAD)
        locked_job.status = EmailJob.Status.PENDING
        locked_job.last_error = reason
        locked_job.lease_expires_at = None
        locked_job.save(update_fields=("status", "last_error", "lease_expires_at", "updated_at"))
        delay = _retry_delay(locked_job.attempt_count)
    return DeliveryOutcome(OutcomeKind.RETRY, retry_after_seconds=delay)


def deliver_email_job(
    job_id: str,
    *,
    limiter: SlidingWindowRateLimiter,
    provider: EmailProvider,
    now_ms: int | None = None,
    admission_id: str | None = None,
) -> DeliveryOutcome:
    """Claim, rate-limit, deliver, and persist one job transition.

    Network I/O happens outside the row-lock transaction. A short database lease
    prevents concurrent duplicate sends; provider idempotency covers the remaining
    crash window after the provider accepted the email but before ``sent`` commits.
    """

    current_status = EmailJob.objects.values_list("status", flat=True).get(pk=job_id)
    if current_status in {EmailJob.Status.SENT, EmailJob.Status.DEAD}:
        return DeliveryOutcome(OutcomeKind.ALREADY_FINAL)

    decision = limiter.allow(now_ms=now_ms, member=admission_id or uuid.uuid4().hex)
    if not decision.allowed:
        return DeliveryOutcome(
            OutcomeKind.THROTTLED,
            retry_after_seconds=max(0.001, decision.retry_after_ms / 1_000),
        )

    now = timezone.now()
    lease_seconds = getattr(settings, "EMAIL_JOB_LEASE_SECONDS", 120)
    with transaction.atomic():
        job = EmailJob.objects.select_for_update().get(pk=job_id)
        if job.status in {EmailJob.Status.SENT, EmailJob.Status.DEAD}:
            return DeliveryOutcome(OutcomeKind.ALREADY_FINAL)
        if (
            job.status == EmailJob.Status.SENDING
            and job.lease_expires_at is not None
            and job.lease_expires_at > now
        ):
            wait = (job.lease_expires_at - now).total_seconds()
            return DeliveryOutcome(OutcomeKind.BUSY, retry_after_seconds=max(0.001, wait))
        job.status = EmailJob.Status.SENDING
        job.attempt_count += 1
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.save(update_fields=("status", "attempt_count", "lease_expires_at", "updated_at"))

    try:
        provider.send(
            recipient=job.recipient,
            template=job.template,
            payload=job.payload,
            idempotency_key=str(job.pk),
        )
    except PermanentProviderError as exc:
        with transaction.atomic():
            locked_job = EmailJob.objects.select_for_update().get(pk=job_id)
            _mark_dead(locked_job, str(exc))
        return DeliveryOutcome(OutcomeKind.DEAD)
    except TemporaryProviderError as exc:
        return _record_temporary_failure(job_id, str(exc))
    except Exception as exc:  # A custom provider must not orphan a durable job.
        logger.exception("unexpected email provider error job_id=%s", job_id)
        return _record_temporary_failure(job_id, f"Unexpected provider error: {exc}")

    with transaction.atomic():
        locked_job = EmailJob.objects.select_for_update().get(pk=job_id)
        locked_job.status = EmailJob.Status.SENT
        locked_job.sent_at = timezone.now()
        locked_job.last_error = ""
        locked_job.lease_expires_at = None
        locked_job.save(
            update_fields=(
                "status",
                "sent_at",
                "last_error",
                "lease_expires_at",
                "updated_at",
            )
        )
    return DeliveryOutcome(OutcomeKind.SENT)


def retry_countdown(outcome: DeliveryOutcome) -> int:
    return max(1, math.ceil(outcome.retry_after_seconds))
