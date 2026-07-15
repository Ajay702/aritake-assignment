from decimal import Decimal

from django.core.management.base import BaseCommand

from orders.context import tenant_context
from orders.models import Customer, Order, OrderItem, Tenant


class Command(BaseCommand):
    help = "Create a small idempotent tenant/order dataset for local API demonstrations."

    def handle(self, *args, **options):
        del args, options
        tenant, _ = Tenant.objects.get_or_create(slug="tenant-a", defaults={"name": "Tenant A"})
        with tenant_context(tenant.pk):
            customer, _ = Customer.objects.get_or_create(
                tenant=tenant,
                email="customer@example.com",
                defaults={"name": "Demo Customer"},
            )
            order, _ = Order.objects.get_or_create(
                tenant=tenant,
                reference="DEMO-001",
                defaults={"customer": customer, "status": Order.Status.PAID},
            )
            OrderItem.objects.get_or_create(
                tenant=tenant,
                order=order,
                sku="DEMO-SKU",
                defaults={"quantity": 2, "unit_price": Decimal("25.00")},
            )
        self.stdout.write(
            self.style.SUCCESS(
                "Created tenant-a. Request the API with Host: tenant-a.example.test."
            )
        )
