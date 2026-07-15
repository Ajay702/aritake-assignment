from django.contrib import admin

from .models import Customer, Order, OrderItem, Tenant


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("slug", "name", "created_at")
    search_fields = ("slug", "name")


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "email")
    search_fields = ("name", "email")
    show_full_result_count = False
    list_per_page = 100


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("reference", "customer", "status", "created_at")
    list_select_related = ("customer",)
    list_filter = ("status",)
    search_fields = ("reference", "customer__email")
    raw_id_fields = ("customer",)
    show_full_result_count = False
    list_per_page = 100


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ("order", "sku", "quantity", "unit_price")
    list_select_related = ("order",)
    raw_id_fields = ("order",)
    search_fields = ("sku", "order__reference")
    show_full_result_count = False
