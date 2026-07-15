from __future__ import annotations

from django.db import models

from .context import require_current_tenant_id


class UnsafeTenantQueryError(RuntimeError):
    """Raised when an ORM API would bypass automatic tenant predicates."""


class TenantWriteViolationError(RuntimeError):
    """Raised when a write tries to cross or change the active tenant boundary."""


class TenantQuerySet(models.QuerySet):
    """A scoped queryset that also guards bulk-write escape hatches."""

    def _validate_instances(self, objects):
        tenant_id = require_current_tenant_id()
        instances = list(objects)
        for instance in instances:
            if instance.tenant_id is None:
                instance.tenant_id = tenant_id
            elif instance.tenant_id != tenant_id:
                raise TenantWriteViolationError(
                    "Cannot write an object belonging to a different tenant."
                )
        return instances

    def update(self, **kwargs):
        if "tenant" in kwargs or "tenant_id" in kwargs:
            raise TenantWriteViolationError("Changing tenant ownership is disabled.")
        return super().update(**kwargs)

    def bulk_create(self, objs, **kwargs):
        return super().bulk_create(self._validate_instances(objs), **kwargs)

    def bulk_update(self, objs, fields, **kwargs):
        if "tenant" in fields or "tenant_id" in fields:
            raise TenantWriteViolationError("Changing tenant ownership is disabled.")
        return super().bulk_update(self._validate_instances(objs), fields, **kwargs)


class TenantManager(models.Manager.from_queryset(TenantQuerySet)):
    """Fail-closed manager for models containing a ``tenant_id`` column.

    Every normal read/write queryset begins with ``WHERE tenant_id = ...``.
    ``raw()`` is rejected because RawQuerySet does not preserve that predicate.
    Both the model's default and base manager point here (see model Meta), so
    reverse relation loading cannot silently fall back to an unscoped manager.
    """

    use_in_migrations = True

    def get_queryset(self) -> TenantQuerySet:
        tenant_id = require_current_tenant_id()
        queryset = TenantQuerySet(self.model, using=self._db, hints=self._hints)
        return queryset.filter(tenant_id=tenant_id)

    def raw(self, *args, **kwargs):
        del args, kwargs
        raise UnsafeTenantQueryError(
            "TenantManager.raw() is disabled because raw SQL can bypass tenant isolation."
        )
