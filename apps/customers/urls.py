"""Namespaced URL routes for customer management (CN12) and loyalty points (CN13)."""

from django.urls import path

from . import views

app_name = "customers"

urlpatterns = [
    path("", views.customer_list, name="list"),
    path("create/", views.customer_create, name="create"),
    path("loyalty/", views.loyalty_list, name="loyalty"),
    path("<str:ma_khach_hang>/", views.customer_detail, name="detail"),
    path("<str:ma_khach_hang>/edit/", views.customer_update, name="update"),
    path("<str:ma_khach_hang>/points/", views.customer_points, name="points"),
    path("<str:ma_khach_hang>/deactivate/", views.customer_deactivate, name="deactivate"),
    path("<str:ma_khach_hang>/reactivate/", views.customer_reactivate, name="reactivate"),
    path("<str:ma_khach_hang>/delete/", views.customer_delete, name="delete"),
]
