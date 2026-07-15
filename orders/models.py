from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models

from .context import require_current_tenant_id
from .managers import TenantManager, TenantWriteViolationError


class Tenant(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=63, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("slug",)

    def __str__(self) -> str:
        return self.name


class TenantOwnedModel(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)

    objects = TenantManager()

    class Meta:
        abstract = True
        base_manager_name = "objects"
        default_manager_name = "objects"

    def save(self, *args, **kwargs):
        tenant_id = require_current_tenant_id()
        if self.tenant_id is None:
            self.tenant_id = tenant_id
        elif self.tenant_id != tenant_id:
            raise TenantWriteViolationError(
                "Cannot save an object belonging to a different tenant."
            )
        return super().save(*args, **kwargs)


class Customer(TenantOwnedModel):
    name = models.CharField(max_length=120)
    email = models.EmailField()

    class Meta(TenantOwnedModel.Meta):
        abstract = False
        constraints = [
            models.UniqueConstraint(
                fields=("tenant", "email"), name="orders_customer_tenant_email_unique"
            )
        ]
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.name} <{self.email}>"


class Order(TenantOwnedModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled"

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="orders")
    reference = models.CharField(max_length=40)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta(TenantOwnedModel.Meta):
        abstract = False
        constraints = [
            models.UniqueConstraint(
                fields=("tenant", "reference"), name="orders_order_tenant_reference_unique"
            )
        ]
        indexes = [
            models.Index(fields=("tenant", "-created_at"), name="orders_tenant_created_idx"),
            models.Index(fields=("tenant", "customer"), name="orders_tenant_customer_idx"),
        ]
        ordering = ("-created_at", "-id")

    def __str__(self) -> str:
        return self.reference

    def clean(self) -> None:
        super().clean()
        if self.customer_id and self.tenant_id and self.customer.tenant_id != self.tenant_id:
            raise ValidationError(
                {"customer": "Customer and order must belong to the same tenant."}
            )


class OrderItem(TenantOwnedModel):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    sku = models.CharField(max_length=80)
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta(TenantOwnedModel.Meta):
        abstract = False
        indexes = [models.Index(fields=("tenant", "order"), name="orders_item_tenant_order_idx")]
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.order.reference}: {self.sku}"

    @property
    def subtotal(self) -> Decimal:
        return self.quantity * self.unit_price

    def clean(self) -> None:
        super().clean()
        if self.order_id and self.tenant_id and self.order.tenant_id != self.tenant_id:
            raise ValidationError({"order": "Order item and order must belong to the same tenant."})
