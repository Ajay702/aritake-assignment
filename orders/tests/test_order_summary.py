from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from orders.context import tenant_context
from orders.models import Customer, Order, OrderItem, Tenant
from orders.summary import (
    broken_order_queryset,
    optimized_order_queryset,
    serialize_order_summary,
)


class OrderSummaryQueryTests(TestCase):
    ORDER_COUNT = 250

    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Profiler tenant", slug="profiler")
        with tenant_context(cls.tenant.pk):
            customers = [
                Customer(
                    tenant=cls.tenant,
                    name=f"Customer {index}",
                    email=f"customer-{index}@example.com",
                )
                for index in range(cls.ORDER_COUNT)
            ]
            Customer.objects.bulk_create(customers)
            orders = [
                Order(
                    tenant=cls.tenant,
                    customer=customer,
                    reference=f"ORDER-{index:04d}",
                    status=Order.Status.PAID,
                )
                for index, customer in enumerate(customers)
            ]
            Order.objects.bulk_create(orders)
            OrderItem.objects.bulk_create(
                [
                    OrderItem(
                        tenant=cls.tenant,
                        order=order,
                        sku=f"SKU-{index}",
                        quantity=2,
                        unit_price=Decimal("12.50"),
                    )
                    for index, order in enumerate(orders)
                ]
            )

    def test_profiler_evidence_n_plus_one_before_and_constant_queries_after(self):
        with tenant_context(self.tenant.pk):
            with CaptureQueriesContext(connection) as broken_queries:
                broken_result = serialize_order_summary(broken_order_queryset())
            with CaptureQueriesContext(connection) as fixed_queries:
                fixed_result = serialize_order_summary(optimized_order_queryset())

        self.assertEqual(broken_result, fixed_result)
        self.assertEqual(len(broken_result), self.ORDER_COUNT)
        # 1 orders query + 250 customer queries + 250 item queries.
        self.assertEqual(len(broken_queries), 501)
        # select_related(customer) joins the first query; prefetch_related(items)
        # performs one bounded second query for every order's items.
        self.assertEqual(len(fixed_queries), 2)

    def test_fixed_query_count_does_not_grow_with_result_size(self):
        with tenant_context(self.tenant.pk):
            with CaptureQueriesContext(connection) as queries:
                serialize_order_summary(optimized_order_queryset()[:200])

        self.assertEqual(len(queries), 2)
