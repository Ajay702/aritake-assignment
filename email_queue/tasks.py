from __future__ import annotations

import uuid

from celery import shared_task

from .provider import get_email_provider
from .rate_limiter import RateLimiterUnavailable, SlidingWindowRateLimiter
from .services import OutcomeKind, deliver_email_job, recover_unpublished_jobs, retry_countdown


@shared_task(
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=None,
    track_started=True,
)
def deliver_email(self, job_id: str) -> str:
    try:
        outcome = deliver_email_job(
            job_id,
            limiter=SlidingWindowRateLimiter(),
            provider=get_email_provider(),
            admission_id=f"{self.request.id}:{uuid.uuid4().hex}",
        )
    except RateLimiterUnavailable as exc:
        raise self.retry(exc=exc, countdown=5, max_retries=None) from exc

    if outcome.kind in {OutcomeKind.THROTTLED, OutcomeKind.BUSY, OutcomeKind.RETRY}:
        raise self.retry(countdown=retry_countdown(outcome), max_retries=None)
    return outcome.kind.value


@shared_task
def recover_unpublished_email_jobs() -> int:
    return recover_unpublished_jobs()
