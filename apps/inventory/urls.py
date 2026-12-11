"""Namespaced URL routes for inventory (CN11)."""

from django.urls import path

from . import views

app_name = "inventory"

urlpatterns = [
    path("", views.stock_list, name="stock"),
]
