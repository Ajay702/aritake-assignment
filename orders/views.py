from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET

from .summary import broken_order_queryset, optimized_order_queryset, serialize_order_summary


@require_GET
def order_summary(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"orders": serialize_order_summary(optimized_order_queryset())})


@require_GET
def broken_order_summary(request: HttpRequest) -> JsonResponse:
    """Kept only as a profiler baseline; mobile clients use ``order_summary``."""

    return JsonResponse({"orders": serialize_order_summary(broken_order_queryset())})
