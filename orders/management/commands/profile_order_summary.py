from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from orders.context import tenant_context
from orders.models import Customer, Order, OrderItem, Tenant
from orders.summary import (
    broken_order_queryset,
    optimized_order_queryset,
    serialize_order_summary,
)


class Command(BaseCommand):
    help = "Reproduce Section 1 query counts against a controlled order dataset."

    def add_arguments(self, parser):
        parser.add_argument("--orders", type=int, default=250)

    def handle(self, *args, **options):
        del args
        count = options["orders"]
        if count < 1:
            raise CommandError("--orders must be at least 1")

        tenant, _ = Tenant.objects.get_or_create(
            slug="query-profiler", defaults={"name": "Query profiler"}
        )
        with tenant_context(tenant.pk):
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            Customer.objects.all().delete()
            customers = [
                Customer(
                    tenant=tenant,
                    name=f"Customer {index}",
                    email=f"profile-{index}@example.com",
                )
                for index in range(count)
            ]
            Customer.objects.bulk_create(customers)
            orders = [
                Order(
                    tenant=tenant,
                    customer=customer,
                    reference=f"PROFILE-{index:06d}",
                    status=Order.Status.PAID,
                )
                for index, customer in enumerate(customers)
            ]
            Order.objects.bulk_create(orders)
            OrderItem.objects.bulk_create(
                [
                    OrderItem(
                        tenant=tenant,
                        order=order,
                        sku=f"PROFILE-SKU-{index}",
                        quantity=2,
                        unit_price=Decimal("12.50"),
                    )
                    for index, order in enumerate(orders)
                ]
            )

            with CaptureQueriesContext(connection) as before:
                serialize_order_summary(broken_order_queryset())
            with CaptureQueriesContext(connection) as after:
                serialize_order_summary(optimized_order_queryset())

        improvement = len(before) / len(after)
        self.stdout.write(f"orders={count}")
        self.stdout.write(f"broken_query_count={len(before)}")
        self.stdout.write(f"fixed_query_count={len(after)}")
        self.stdout.write(f"query_reduction={improvement:.1f}x")
