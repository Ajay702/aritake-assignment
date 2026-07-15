from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from .models import Order


def broken_order_queryset():
    """Regression example: related customer/items are loaded once per order."""

    return Order.objects.order_by("id")


def optimized_order_queryset():
    """Two SQL statements total: orders+customers, then all matching items."""

    return Order.objects.select_related("customer").prefetch_related("items").order_by("id")


def serialize_order_summary(orders: Iterable[Order]) -> list[dict[str, Any]]:
    summaries = []
    for order in orders:
        items = list(order.items.all())
        summaries.append(
            {
                "id": order.pk,
                "reference": order.reference,
                "status": order.status,
                "customer": {
                    "id": order.customer_id,
                    "name": order.customer.name,
                    "email": order.customer.email,
                },
                "item_count": sum(item.quantity for item in items),
                "total": str(sum((item.subtotal for item in items), start=Decimal("0"))),
            }
        )
    return summaries
