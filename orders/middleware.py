from __future__ import annotations

from asgiref.sync import iscoroutinefunction, markcoroutinefunction
from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse

from .context import tenant_context
from .models import Tenant


def _tenant_required_response(request: HttpRequest) -> JsonResponse | None:
    if request.path.startswith("/api/orders/"):
        return JsonResponse(
            {"detail": (f"Use a tenant subdomain such as <slug>.{settings.TENANT_BASE_DOMAIN}.")},
            status=400,
        )
    return None


def tenant_slug_from_host(host: str) -> str | None:
    """Return the tenant slug for ``<slug>.<TENANT_BASE_DOMAIN>``."""

    hostname = host.partition(":")[0].lower().rstrip(".")
    suffix = f".{settings.TENANT_BASE_DOMAIN}"
    if not hostname.endswith(suffix):
        return None
    slug = hostname[: -len(suffix)]
    # Nested subdomains are rejected instead of guessing which segment is a tenant.
    if not slug or "." in slug:
        return None
    return slug


class TenantMiddleware:
    """Bind subdomain tenant identity for exactly one sync or async request."""

    sync_capable = True
    async_capable = True

    def __init__(self, get_response):
        self.get_response = get_response
        self.is_async = iscoroutinefunction(get_response)
        if self.is_async:
            markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if self.is_async:
            return self.__acall__(request)
        return self.__scall(request)

    def __scall(self, request: HttpRequest) -> HttpResponse:
        slug = tenant_slug_from_host(request.get_host())
        if slug is None:
            response = _tenant_required_response(request)
            if response is not None:
                return response
            return self.get_response(request)
        try:
            tenant = Tenant.objects.only("id", "slug", "name").get(slug=slug)
        except Tenant.DoesNotExist:
            return JsonResponse({"detail": "Unknown tenant."}, status=404)
        request.tenant = tenant
        with tenant_context(tenant.pk):
            return self.get_response(request)

    async def __acall__(self, request: HttpRequest) -> HttpResponse:
        slug = tenant_slug_from_host(request.get_host())
        if slug is None:
            response = _tenant_required_response(request)
            if response is not None:
                return response
            return await self.get_response(request)
        try:
            tenant = await Tenant.objects.only("id", "slug", "name").aget(slug=slug)
        except Tenant.DoesNotExist:
            return JsonResponse({"detail": "Unknown tenant."}, status=404)
        request.tenant = tenant
        with tenant_context(tenant.pk):
            return await self.get_response(request)
