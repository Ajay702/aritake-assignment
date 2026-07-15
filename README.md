# Artikate Studio Backend Assessment

A runnable Django submission covering all four required assessment sections:

| Section | Implementation |
| --- | --- |
| 1. Broken order summary | Reproducible `2N + 1` query path, optimized two-query endpoint, django-silk integration, and measured evidence |
| 2. Async job queue | Celery + Redis, atomic Lua sliding window, exponential retry, database dead letters, late acknowledgement, and a 500-job system test |
| 3. Tenant isolation | Fail-closed `TenantManager`, subdomain middleware, `ContextVar` request state, blocked raw queries, and negative isolation tests |
| 4. Architecture review | Two 200-350 word answers in `ANSWERS.md` |

The implementation uses SQLite so a reviewer can start in minutes. Redis remains part of the queue path because broker durability and atomic rate limiting are core requirements.

## Quick start

Prerequisites: Python 3.13 (3.10+ is supported), Docker, and Docker Compose.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d redis
python manage.py migrate
python manage.py seed_demo
```

Run Django and Celery in separate terminals:

```bash
source .venv/bin/activate
python manage.py runserver
```

```bash
source .venv/bin/activate
celery -A config worker --beat --loglevel=INFO --concurrency=4
```

The health check is at `http://localhost:8000/health/`. Tenant-owned APIs resolve the tenant from `<slug>.example.test`; this request uses the seeded tenant without changing `/etc/hosts`:

```bash
curl --resolve tenant-a.example.test:8000:127.0.0.1 \
  http://tenant-a.example.test:8000/api/orders/summary/
```

The intentionally broken profiler baseline is `/api/orders/summary/broken/`. It is not the client route.

## Queue demo

The local default provider is `console`: it logs delivery metadata and does not contact a third party. With Redis and the worker running:

```bash
curl -X POST http://localhost:8000/api/email-jobs/ \
  -H 'Content-Type: application/json' \
  -d '{"recipient":"buyer@example.com","template":"order-confirmation","payload":{"order_id":42}}'
```

Use the returned UUID to inspect durable state:

```bash
curl http://localhost:8000/api/email-jobs/JOB_UUID/
```

Submit a live burst:

```bash
python manage.py enqueue_demo_emails --count 500
```

Redis never admits more than 200 provider attempts in any rolling 60-second interval. Throttled Celery tasks retry with a countdown; no worker calls `time.sleep()`.

Set `EMAIL_PROVIDER=http`, `EMAIL_PROVIDER_URL`, and optionally `EMAIL_PROVIDER_API_KEY` to use the included HTTP adapter. It sends the job UUID in `Idempotency-Key`.

## Tests and verification

The default suite is service-independent and deterministic:

```bash
pytest
ruff check .
python manage.py check
python manage.py makemigrations --check --dry-run
```

The 500-job test creates 500 durable `EmailJob` rows, drives the same delivery state machine used by Celery against a deterministic Redis `EVAL` contract, injects one provider failure, and asserts all jobs finish, 501 provider attempts stay within the rolling limit, and the failed job has exactly two attempts.

Run the production Lua script against live Redis as well:

```bash
REDIS_INTEGRATION_URL=redis://localhost:6379/15 pytest -m redis_integration -q
```

Reproduce the Section 1 measurement:

```bash
python manage.py profile_order_summary --orders 250
```

Expected output is 501 queries before and 2 after. django-silk is mounted at `http://localhost:8000/silk/`; request both summary routes with the tenant host to inspect individual SQL statements and timings.

## Configuration

Environment variables are documented in `.env.example`; no credentials are committed. Important queue defaults are:

- `REDIS_URL=redis://localhost:6379/0`
- `EMAIL_RATE_LIMIT=200` and `EMAIL_RATE_WINDOW_MS=60000` in settings
- `CELERY_TASK_ACKS_LATE=True`
- `CELERY_TASK_REJECT_ON_WORKER_LOST=True`
- `CELERY_TASK_ACKS_ON_FAILURE_OR_TIMEOUT=False`
- `CELERY_WORKER_PREFETCH_MULTIPLIER=1`
- Redis visibility timeout: 300 seconds

Production should use PostgreSQL, a highly available Redis deployment, authenticated profiler access, and real secret management. See `DESIGN.md` for queue trade-offs and `ANSWERS.md` for the requested incident and architecture reasoning.
# ajay-aritake
