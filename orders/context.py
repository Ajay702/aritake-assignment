"""Request-safe tenant context.

ContextVar is task-local as well as thread-local, so concurrent async requests on
one event-loop thread do not overwrite one another's tenant identity.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token


class TenantContextMissingError(RuntimeError):
    """Raised when tenant-owned data is queried without an active tenant."""


_current_tenant_id: ContextVar[int | None] = ContextVar("current_tenant_id", default=None)


def get_current_tenant_id() -> int | None:
    return _current_tenant_id.get()


def require_current_tenant_id() -> int:
    tenant_id = get_current_tenant_id()
    if tenant_id is None:
        raise TenantContextMissingError(
            "Tenant-scoped ORM access requires an active tenant context. "
            "Bind it in TenantMiddleware or tenant_context()."
        )
    return tenant_id


def bind_tenant(tenant_id: int) -> Token[int | None]:
    return _current_tenant_id.set(tenant_id)


def reset_tenant(token: Token[int | None]) -> None:
    _current_tenant_id.reset(token)


@contextmanager
def tenant_context(tenant_id: int) -> Iterator[None]:
    token = bind_tenant(tenant_id)
    try:
        yield
    finally:
        reset_tenant(token)
