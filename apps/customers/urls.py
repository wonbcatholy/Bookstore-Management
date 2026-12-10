"""Namespaced URL routes for customer management (CN12)."""

from django.urls import path

from . import views

app_name = "customers"

urlpatterns = [
    path("", views.customer_list, name="list"),
    path("create/", views.customer_create, name="create"),
    path("<str:ma_khach_hang>/", views.customer_detail, name="detail"),
    path("<str:ma_khach_hang>/edit/", views.customer_update, name="update"),
]
