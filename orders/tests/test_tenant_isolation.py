from __future__ import annotations

import asyncio

from asgiref.sync import async_to_sync
from django.test import Client, TestCase

from orders.context import (
    TenantContextMissingError,
    get_current_tenant_id,
    tenant_context,
)
from orders.managers import TenantWriteViolationError, UnsafeTenantQueryError
from orders.models import Customer, Order, Tenant


class TenantIsolationTests(TestCase):
    def setUp(self):
        self.tenant_a = Tenant.objects.create(name="Tenant A", slug="tenant-a")
        self.tenant_b = Tenant.objects.create(name="Tenant B", slug="tenant-b")
        with tenant_context(self.tenant_a.pk):
            customer_a = Customer.objects.create(
                tenant=self.tenant_a, name="Alice", email="alice@example.com"
            )
            self.order_a = Order.objects.create(
                tenant=self.tenant_a, customer=customer_a, reference="A-001"
            )
        with tenant_context(self.tenant_b.pk):
            customer_b = Customer.objects.create(
                tenant=self.tenant_b, name="Bob", email="bob@example.com"
            )
            self.order_b = Order.objects.create(
                tenant=self.tenant_b, customer=customer_b, reference="B-001"
            )

    def test_objects_all_and_base_manager_are_automatically_scoped(self):
        with tenant_context(self.tenant_a.pk):
            self.assertEqual(list(Order.objects.all()), [self.order_a])
            self.assertEqual(list(Order._base_manager.all()), [self.order_a])

        with tenant_context(self.tenant_b.pk):
            self.assertEqual(list(Order.objects.all()), [self.order_b])
            self.assertEqual(list(Order._base_manager.all()), [self.order_b])

    def test_tenant_a_cannot_fetch_or_mutate_tenant_b_order(self):
        with tenant_context(self.tenant_a.pk):
            with self.assertRaises(Order.DoesNotExist):
                Order.objects.get(pk=self.order_b.pk)
            self.assertFalse(Order.objects.filter(pk=self.order_b.pk).exists())
            updated = Order.objects.filter(pk=self.order_b.pk).update(status=Order.Status.PAID)
            self.assertEqual(updated, 0)

        with tenant_context(self.tenant_b.pk):
            self.order_b.refresh_from_db()
            self.assertEqual(self.order_b.status, Order.Status.PENDING)

    def test_missing_context_fails_closed_and_raw_is_disabled(self):
        with self.assertRaises(TenantContextMissingError):
            Order.objects.all()
        with self.assertRaises(UnsafeTenantQueryError):
            Order.objects.raw("SELECT * FROM orders_order")

    def test_cross_tenant_create_and_ownership_update_are_rejected(self):
        with tenant_context(self.tenant_a.pk):
            with self.assertRaises(TenantWriteViolationError):
                Order.objects.create(
                    tenant=self.tenant_b,
                    customer_id=self.order_b.customer_id,
                    reference="ILLEGAL",
                )
            with self.assertRaises(TenantWriteViolationError):
                Order.objects.filter(pk=self.order_a.pk).update(tenant=self.tenant_b)

    def test_middleware_binds_subdomain_and_always_cleans_context(self):
        client = Client()

        response = client.get("/api/orders/summary/", HTTP_HOST="tenant-a.example.test")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([order["reference"] for order in response.json()["orders"]], ["A-001"])
        self.assertIsNone(get_current_tenant_id())

    def test_unknown_subdomain_returns_not_found_without_leaking_context(self):
        response = Client().get("/api/orders/summary/", HTTP_HOST="missing.example.test")

        self.assertEqual(response.status_code, 404)
        self.assertIsNone(get_current_tenant_id())

    def test_tenant_owned_api_without_subdomain_fails_closed(self):
        response = Client().get("/api/orders/summary/", HTTP_HOST="localhost")

        self.assertEqual(response.status_code, 400)
        self.assertIsNone(get_current_tenant_id())


class AsyncTenantContextTests(TestCase):
    def test_contextvars_isolate_concurrent_async_tasks(self):
        async def worker(tenant_id: int) -> tuple[int, int]:
            with tenant_context(tenant_id):
                before = get_current_tenant_id()
                await asyncio.sleep(0)
                return before, get_current_tenant_id()

        async def scenario():
            return await asyncio.gather(worker(101), worker(202))

        results = async_to_sync(scenario)()

        self.assertEqual(results, [(101, 101), (202, 202)])
        self.assertIsNone(get_current_tenant_id())
