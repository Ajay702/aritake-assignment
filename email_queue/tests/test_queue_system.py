from __future__ import annotations

import heapq
import math
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings

from email_queue.models import DeadLetter, EmailJob
from email_queue.rate_limiter import SlidingWindowRateLimiter
from email_queue.services import (
    OutcomeKind,
    deliver_email_job,
    enqueue_email,
    recover_unpublished_jobs,
)
from email_queue.tasks import deliver_email
from email_queue.tests.fakes import InMemoryRedisEval, RecordingProvider


@override_settings(
    EMAIL_RATE_LIMIT=200,
    EMAIL_RATE_WINDOW_MS=60_000,
    EMAIL_RETRY_BASE_SECONDS=2,
    EMAIL_RETRY_MAX_SECONDS=60,
)
class QueueSystemTests(TestCase):
    def test_500_job_burst_loses_nothing_respects_limit_and_retries_failure(self):
        jobs = [
            EmailJob(
                recipient=f"customer-{index}@example.com",
                template="order-confirmation",
                payload={"order_id": index},
                max_attempts=3,
            )
            for index in range(500)
        ]
        EmailJob.objects.bulk_create(jobs)
        failing_job_id = str(jobs[0].pk)

        redis_double = InMemoryRedisEval()
        limiter = SlidingWindowRateLimiter(
            redis_double, key="queue-500", limit=200, window_ms=60_000
        )
        provider = RecordingProvider(fail_once_job_id=failing_job_id)

        sequence = 0
        scheduled = [(0, index, str(job.pk)) for index, job in enumerate(jobs)]
        heapq.heapify(scheduled)
        processed_events = 0
        while scheduled:
            now_ms, _, job_id = heapq.heappop(scheduled)
            processed_events += 1
            self.assertLess(processed_events, 5_000, "queue simulation did not converge")
            provider.current_time_ms = now_ms
            outcome = deliver_email_job(
                job_id,
                limiter=limiter,
                provider=provider,
                now_ms=now_ms,
                admission_id=f"event-{processed_events}",
            )
            if outcome.kind in {
                OutcomeKind.THROTTLED,
                OutcomeKind.BUSY,
                OutcomeKind.RETRY,
            }:
                sequence += 1
                delay_ms = max(1, math.ceil(outcome.retry_after_seconds * 1_000))
                heapq.heappush(scheduled, (now_ms + delay_ms, 500 + sequence, job_id))

        self.assertEqual(EmailJob.objects.count(), 500)
        self.assertEqual(EmailJob.objects.filter(status=EmailJob.Status.SENT).count(), 500)
        self.assertEqual(EmailJob.objects.filter(status=EmailJob.Status.DEAD).count(), 0)
        self.assertEqual(DeadLetter.objects.count(), 0)

        failed_job = EmailJob.objects.get(pk=failing_job_id)
        self.assertEqual(failed_job.attempt_count, 2)
        self.assertEqual(provider.attempts_by_job[failing_job_id], 2)
        self.assertEqual(len(provider.attempts), 501)

        # Every provider attempt, including the intentional failure, consumed a
        # Redis slot. No rolling 60-second interval contains more than 200 calls.
        for timestamp in provider.attempts:
            calls_in_window = sum(
                timestamp - 60_000 < attempt <= timestamp for attempt in provider.attempts
            )
            self.assertLessEqual(calls_in_window, 200)

    def test_temporary_failures_exhaust_attempts_into_dead_letter(self):
        job = EmailJob.objects.create(
            recipient="failure@example.com",
            template="alert",
            payload={"message": "test"},
            max_attempts=2,
        )
        limiter = SlidingWindowRateLimiter(
            InMemoryRedisEval(), key="dead-letter", limit=200, window_ms=60_000
        )
        provider = RecordingProvider(always_fail=True)

        first = deliver_email_job(
            str(job.pk),
            limiter=limiter,
            provider=provider,
            now_ms=0,
            admission_id="first",
        )
        second = deliver_email_job(
            str(job.pk),
            limiter=limiter,
            provider=provider,
            now_ms=2_000,
            admission_id="second",
        )

        self.assertEqual(first.kind, OutcomeKind.RETRY)
        self.assertEqual(first.retry_after_seconds, 2)
        self.assertEqual(second.kind, OutcomeKind.DEAD)
        job.refresh_from_db()
        self.assertEqual(job.status, EmailJob.Status.DEAD)
        self.assertEqual(job.attempt_count, 2)
        self.assertTrue(DeadLetter.objects.filter(job=job).exists())

    def test_completed_job_is_idempotent(self):
        job = EmailJob.objects.create(
            recipient="success@example.com", template="otp", payload={"code": "123456"}
        )
        limiter = SlidingWindowRateLimiter(
            InMemoryRedisEval(), key="idempotent", limit=200, window_ms=60_000
        )
        provider = RecordingProvider()

        first = deliver_email_job(
            str(job.pk), limiter=limiter, provider=provider, now_ms=0, admission_id="one"
        )
        second = deliver_email_job(
            str(job.pk), limiter=limiter, provider=provider, now_ms=1, admission_id="two"
        )

        self.assertEqual(first.kind, OutcomeKind.SENT)
        self.assertEqual(second.kind, OutcomeKind.ALREADY_FINAL)
        self.assertEqual(len(provider.attempts), 1)

    def test_celery_task_requests_late_ack_and_worker_loss_rejection(self):
        self.assertTrue(deliver_email.acks_late)
        self.assertTrue(deliver_email.reject_on_worker_lost)
        self.assertIsNone(deliver_email.max_retries)
        self.assertFalse(deliver_email.app.conf.task_acks_on_failure_or_timeout)

    def test_broker_outage_keeps_job_in_outbox_until_recovery_publishes_it(self):
        with patch(
            "email_queue.tasks.deliver_email.apply_async",
            side_effect=OSError("broker unavailable"),
        ):
            job = enqueue_email(
                recipient="durable@example.com",
                template="alert",
                payload={"message": "persist first"},
            )

        job.refresh_from_db()
        self.assertEqual(job.status, EmailJob.Status.PENDING)
        self.assertEqual(job.celery_task_id, "")

        with patch(
            "email_queue.tasks.deliver_email.apply_async",
            return_value=SimpleNamespace(id="recovered-task-id"),
        ) as publish:
            published = recover_unpublished_jobs()

        self.assertEqual(published, 1)
        publish.assert_called_once_with(args=(str(job.pk),))
        job.refresh_from_db()
        self.assertEqual(job.celery_task_id, "recovered-task-id")
