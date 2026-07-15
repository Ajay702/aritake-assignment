# Section 1 Profiler Evidence

## Controlled measurement

Environment:

- Python 3.13.7
- Django 5.2.16
- SQLite local assessment database
- 250 orders, 250 distinct customers, one item per order

Command:

```bash
python manage.py migrate
python manage.py profile_order_summary --orders 250
```

Measured output:

```text
orders=250
broken_query_count=501
fixed_query_count=2
query_reduction=250.5x
```

Both paths pass through the same serializer and the regression test asserts their complete JSON structures are equal.

## Query shapes

Before:

- 1 query loads orders.
- 250 near-identical queries lazily load `Order.customer` by foreign key.
- 250 near-identical queries lazily load `Order.items` by order ID.
- Total: `1 + N + N = 501`.

After:

- 1 joined query loads orders and customers through `select_related("customer")`.
- 1 query loads every item through `prefetch_related("items")`, and Django associates them in memory.
- Total: 2, independent of order count for this relation graph.

## django-silk integration

`silk` is installed, `silk.middleware.SilkyMiddleware` is enabled, and `silk.urls` is mounted at `/silk/`. To inspect the request trace:

```bash
python manage.py seed_demo
python manage.py runserver
```

Request both endpoints with a tenant host:

```bash
curl --resolve tenant-a.example.test:8000:127.0.0.1 \
  http://tenant-a.example.test:8000/api/orders/summary/broken/

curl --resolve tenant-a.example.test:8000:127.0.0.1 \
  http://tenant-a.example.test:8000/api/orders/summary/
```

Then open `http://localhost:8000/silk/` and compare the SQL panels. The exact high-cardinality counts above are guarded by `orders/tests/test_order_summary.py`; a future removal of eager loading fails the suite.
