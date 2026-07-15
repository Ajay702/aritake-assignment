# Written Answers

## Section 1 - Diagnose a Broken System

### Incident investigation log

1. **Bound the symptom.** I would compare p50/p95/p99 latency, timeout rate, and affected order-count buckets before and after the deployment. The sharp boundary near 200 orders suggests work proportional to result size rather than a constant network failure.
2. **Establish the change set.** “No view change” does not mean no execution-path change. I would diff dependency locks, settings, feature flags, model managers/queryset helpers, serializer code, migrations, and database statistics between releases. I would also confirm that mobile clients send the same parameters.
3. **Rule out database contention first.** I would inspect connection-pool exhaustion, long transactions, locks, CPU/I/O, and slow-query logs. A blocked indexed query and hundreds of fast repeated queries require different fixes.
4. **Reproduce with controlled cardinality.** I would seed users with 1, 50, 200, and 250 orders, then capture `/api/orders/summary/` in django-silk. Query count increasing linearly with orders is the discriminating observation.
5. **Group SQL fingerprints.** The broken path emits one order query, one repeated customer query per order, and one repeated item query per order: `2N + 1`. The identical SQL shapes with different foreign-key parameters identify lazy relation loading.
6. **Check plans rather than assume indexes.** `QuerySet.explain()`/database `EXPLAIN ANALYZE` on the three shapes confirms indexed primary/foreign-key lookups are individually cheap. The problem is round-trip count, not a missing-index sequential scan.
7. **Trace the regression.** In this constructed incident, a shared queryset helper lost its eager-loading calls during the deployment; the unchanged view still called that helper. I would verify by restoring the previous helper locally and comparing Silk traces.
8. **Fix, prove, and guard.** Deploy `select_related("customer")` plus `prefetch_related("items")`, add a query-count regression test at high cardinality, monitor latency/database calls, and keep the broken route only as local profiler evidence.

### Root cause and fix

The root-cause category is an **N+1 ORM query regression**. `Order.customer` is a forward `ForeignKey`; without `select_related`, Django resolves it lazily with a separate SQL query for each `Order`. `Order.items` is a reverse one-to-many relation; each `order.items.all()` is another query without prefetching.

`select_related("customer")` adds a SQL join and hydrates each `Customer` from the order result set. `prefetch_related("items")` issues one second query with an `order_id IN (...)` predicate, then joins the returned objects to orders in Python. For 250 orders the implementation falls from 501 statements to 2 while returning identical JSON. The test also proves the fixed query count stays at two when the result size grows. django-silk is installed, its middleware is enabled, and `/silk/` is mounted. Exact commands and output are in `docs/profiler-evidence.md`.

## Section 2 - Worker SIGKILL

The task uses Celery's `acks_late=True`, so Redis is not acknowledged before execution. `task_reject_on_worker_lost=True` tells the parent not to acknowledge when its child disappears, `task_acks_on_failure_or_timeout=False` avoids acknowledging unexpected failures, and `worker_prefetch_multiplier=1` bounds reserved tasks. If the entire worker is SIGKILL'd, its Redis connection vanishes; the unacknowledged delivery becomes eligible for restoration after the configured 300-second visibility timeout and another worker receives it.

This prevents loss but produces **at-least-once**, not exactly-once, execution. The database row is durable, final `sent`/`dead` states are no-ops on redelivery, and a `sending` lease blocks concurrent workers but expires so abandoned work can recover. There is still an unavoidable crash window after the provider accepts an email and before Django commits `sent`. Every provider request therefore carries the stable `EmailJob` UUID as `Idempotency-Key`. A provider that honors that key deduplicates the replay. Without provider-side idempotency, no Celery setting can atomically commit both the external side effect and the local database row; duplicate reconciliation would be required.

## Section 3 - Async tenant-scoping failure modes

Classic `threading.local()` assumes one request owns one operating-system thread until completion. Under ASGI, many async views interleave on the same event-loop thread. Request A can set tenant A, await database or network I/O, then request B sets tenant B on that same thread. When A resumes, it reads B's value and can query the wrong tenant. Thread-pool hops through `sync_to_async` add another hazard: worker-thread local state is not automatically the event-loop thread's state. Cleanup is also fragile when cancellation or exceptions skip an ordinary assignment reset.

This implementation uses Python `contextvars.ContextVar`. The tenant ID follows the current async task rather than the physical thread, and Django/asgiref propagates context across supported sync/async boundaries. `TenantMiddleware` handles both sync and async callables and wraps the entire downstream request in `tenant_context()`, whose `finally` resets the exact `Token`; concurrent tasks therefore remain isolated and failures cannot leave stale context behind. The manager fails closed with `TenantContextMissingError`, applies `tenant_id` in `get_queryset()`, is configured as both default and base manager, and rejects `raw()` because `RawQuerySet` cannot preserve the predicate. Direct SQL and deliberately replacing the model manager remain privileged escape hatches and must be prohibited by code review/database permissions.

## Section 4 - Written Architecture Review

### Question A - Django Admin Performance

First I would separate the expensive result query from pagination counts. Django's `ChangeList` constructs a `Paginator`; on a large table its `count` property runs `SELECT COUNT(*)`, and `show_full_result_count=True` can request another unfiltered count after filters. I would set `ModelAdmin.show_full_result_count = False`, inspect the remaining paginator SQL, and, if exact page totals are not a product requirement, override `ModelAdmin.paginator` with a PostgreSQL-aware paginator that uses a bounded/estimated count. That makes totals approximate, so the UI must say so. I would also keep `list_per_page` modest.

Second I would find N+1 relations caused by `list_display`, callables, and `__str__()` methods. A row rendering `obj.customer.company.name` can execute one or two queries per result. I would set `ModelAdmin.list_select_related = ("customer", "customer__company")` for single-valued relationships and override `get_queryset()` with targeted `prefetch_related()` for many-valued displays. Expensive calculated columns should use `annotate()` once or be removed from the list page. django-silk or `CaptureQueriesContext` should show a bounded count as page size grows.

Third I would inspect search, filters, and ordering rather than the primary-key index. `search_fields = ("name", "description")` uses case-insensitive containment and commonly produces `%term%` scans; related `list_filter` choices can also issue large `DISTINCT` queries, while ordering by an unindexed column forces a wide sort. I would narrow `search_fields`, use PostgreSQL full-text/trigram indexes when substring search is required, replace high-cardinality filters with a `SimpleListFilter`, and add a composite index matching the actual `WHERE` plus `ORDER BY` from `get_queryset()`. Each change sacrifices flexibility or adds index write/storage cost, so I would choose from captured SQL and `EXPLAIN (ANALYZE, BUFFERS)`, not guesswork.

### Question B - Pagination Trade-offs

Offset pagination maps naturally to Django's `Paginator` or DRF `PageNumberPagination`: clients request `LIMIT 50 OFFSET 5000`, can jump to page 101, and receive an intuitive total if the API runs `COUNT(*)`. The database still has to walk or discard the first 5,000 ordered rows; deep offsets become progressively slower even with an ordering index. Under concurrent mutation it is position-based: an insertion before the current offset can duplicate a row on the next page, while a deletion can cause a row to be skipped. Those inconsistencies are especially visible during mobile infinite scroll. Exact counts add another potentially expensive query.

Cursor pagination, such as DRF `CursorPagination`, encodes the last ordering values and requests a keyset predicate like `WHERE (created_at, id) < (?, ?) ORDER BY created_at DESC, id DESC LIMIT 51`. With a composite index on `(created_at, id)`, work is proportional to page size rather than distance from page one. Newer inserts do not shift the continuation boundary, so a scrolling session avoids offset-style duplicates/skips. The ordering must be stable, effectively unique, and immutable; I use `id` as a tie-breaker. Cursors are opaque, cannot jump directly to an arbitrary page, and do not provide a cheap exact total. Updating an ordering field can still move a record across the boundary.

For an activity feed or 10,000-record mobile infinite scroll, I would choose cursor pagination and return `next_cursor` without an exact count. I would choose offset for small, slowly changing admin/report datasets where page numbers, direct jumps, and exports matter more than deep-page latency. If a legacy endpoint must preserve offset semantics, I would cap maximum page depth, enforce indexed deterministic ordering, and document that mutations make the sequence a best-effort view rather than a snapshot. True snapshot consistency across many requests requires a database snapshot or materialized result set, which has substantial lifetime and storage costs.
