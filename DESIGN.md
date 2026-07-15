# Section 2 - Rate-Limited Async Job Queue

## Decision

I chose Celery with Redis as broker/result backend, a Django database record as the durable business state for each email, and a Redis sorted-set sliding-window limiter executed by one Lua script.

The flow is:

1. `enqueue_email()` first inserts an `EmailJob(status=pending)` and publishes only after the database transaction commits. If the broker is unavailable, the row remains an outbox record with an empty task ID; a 10-second Celery Beat recovery task republishes it when Redis returns.
2. A worker checks the durable status, asks Redis to admit the provider attempt, and claims the row under `select_for_update()` with a 120-second lease.
3. The provider receives the job UUID as its idempotency key.
4. Success commits `sent`. A retryable error commits `pending` and returns an exponential countdown. A permanent error, or the last temporary failure, commits `dead` and creates a `DeadLetter` snapshot.

Celery transports work; `EmailJob` is the source of truth. Result-backend keys can expire without losing whether an email was sent or dead-lettered.

## Alternatives considered

### Celery + Redis - chosen

Celery already supplies distributed workers, delayed retries, Redis broker acknowledgement tracking, task inspection, and mature operational tooling. It handles the 2,000-request burst without tying up Django request workers. Its costs are additional processes, broker operations, and at-least-once rather than exactly-once delivery. Correctness therefore needs durable job state, leases, and provider idempotency; Celery alone is not the database of record.

### Django Q

Django Q has a smaller Django-centric API and an ORM broker option that can reduce local infrastructure. The trade-off is a smaller operational ecosystem, fewer teams familiar with its failure semantics, and no advantage for this requirement because Redis is still needed for the atomic global rate limiter. Choosing it would replace familiar Celery controls (`acks_late`, `reject_on_worker_lost`, Redis visibility timeout) without removing the hard distributed-systems work.

### Custom queue

A custom Redis Streams design could use consumer groups, `XREADGROUP`, `XACK`, and `XAUTOCLAIM` to recover abandoned work. It offers precise control and one less framework abstraction, but requires implementing scheduling, exponential retry queues, dead-letter movement, worker heartbeats, observability, graceful shutdown, and deployment conventions. That is disproportionate for this task and creates more failure surfaces than it removes.

## Rate limiter

The limiter stores admitted attempts in one Redis sorted set. Scores are epoch milliseconds; members are unique attempt IDs. One `EVAL` performs:

1. `ZREMRANGEBYSCORE key -inf now-window`
2. `ZCARD key`
3. if full, `ZRANGE ... WITHSCORES` to calculate the earliest safe retry time
4. otherwise `ZADD key now member` and `PEXPIRE key 2*window`

Lua makes cleanup, count, and insertion a single atomic Redis operation. Two workers cannot both observe slot 200 as available. Denied tasks use Celery `retry(countdown=...)`; workers never sleep.

I chose a sliding window because the provider expresses a true per-minute ceiling. A fixed window allows 200 sends at `12:00:59.999` and another 200 at `12:01:00.000`. A token bucket deliberately permits a configured burst; useful for smoothing throughput, but a full 200-token bucket can violate a provider's rolling-window interpretation. The sorted set costs `O(log N)` per insertion and stores at most roughly the limit; with a limit of 200 this is a good accuracy/complexity trade.

Redis failure is **fail closed**. `RateLimiterUnavailable` causes a five-second Celery retry before the provider call. Failing open could exceed the contract across every worker and lead to provider suspension. The availability sacrifice is explicit: queued email waits while Redis is unavailable.

## Retry and dead-letter policy

Provider attempts are counted in the database, independently of Celery's retry counter. Temporary failures back off at `2^(attempt-1) * 2` seconds, capped at 60 seconds. Rate-limit deferrals do not consume a provider attempt. HTTP 429/5xx, timeout, and network errors are temporary; ordinary 4xx errors are permanent. After `max_attempts` (default five), the job and a payload snapshot move to durable dead-letter state for operator inspection/replay.

The task has `max_retries=None` because rate-limit and Redis-outage deferrals may legitimately outlive five provider attempts. The database attempt counter, not message redelivery count, bounds provider failures.

## SIGKILL and in-flight tasks

`acks_late=True` delays acknowledgement until the task returns. `task_reject_on_worker_lost=True` prevents Celery from acknowledging merely because a child process disappeared. `task_acks_on_failure_or_timeout=False` leaves unexpected crashes unacknowledged, and `worker_prefetch_multiplier=1` limits reserved work per process. With Redis transport, an unacknowledged message is restored after connection loss/visibility timeout (configured to 300 seconds), then another worker receives it.

That is at-least-once delivery. A SIGKILL can happen after the provider accepted the email but before `sent` commits. The row lease prevents simultaneous workers, and expiry lets a redelivery recover an abandoned `sending` row. The provider idempotency key is always the stable job UUID, so repeating the external request should return the original result rather than send twice. If a provider offers no idempotency contract, exactly-once external delivery cannot be guaranteed by Celery or a local database transaction; the honest fallback is reconciliation and accepting a small duplicate window.

## Test strategy

`test_500_job_burst_loses_nothing_respects_limit_and_retries_failure` creates 500 database jobs and drives the production delivery state machine with a virtual clock. The Redis double implements the single `EVAL` boundary under a lock, so the test runs quickly without wall-clock sleeps. It asserts 500 sent rows, zero dead letters, no rolling interval above 200 provider calls, and exactly two attempts for the intentional failure. A separate opt-in test sends the actual Lua script to live Redis.

This separates deterministic business verification from infrastructure smoke testing. A live demonstration can run a Celery worker, Redis, and `enqueue_demo_emails --count 500` as described in the README.
