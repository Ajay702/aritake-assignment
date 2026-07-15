from django.urls import path

from . import views

urlpatterns = [
    path("summary/", views.order_summary, name="order-summary"),
    path("summary/broken/", views.broken_order_summary, name="broken-order-summary"),
]
