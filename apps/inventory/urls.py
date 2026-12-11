"""Namespaced URL routes for inventory (CN09 suppliers, CN11 stock)."""

from django.urls import path

from . import supplier_views, views

app_name = "inventory"

urlpatterns = [
    path("", views.stock_list, name="stock"),
    path("suppliers/", supplier_views.supplier_list, name="supplier_list"),
    path("suppliers/add/", supplier_views.supplier_create, name="supplier_create"),
    path(
        "suppliers/<path:code>/edit/",
        supplier_views.supplier_update,
        name="supplier_update",
    ),
    path(
        "suppliers/<path:code>/discontinue/",
        supplier_views.supplier_discontinue,
        name="supplier_discontinue",
    ),
    path(
        "suppliers/<path:code>/reactivate/",
        supplier_views.supplier_reactivate,
        name="supplier_reactivate",
    ),
    path(
        "suppliers/<path:code>/delete/",
        supplier_views.supplier_delete,
        name="supplier_delete",
    ),
    path(
        "suppliers/<path:code>/",
        supplier_views.supplier_detail,
        name="supplier_detail",
    ),
]
