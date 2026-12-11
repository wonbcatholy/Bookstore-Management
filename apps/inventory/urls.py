"""Namespaced URL routes for inventory (CN09 suppliers, CN10 imports, CN11 stock)."""

from django.urls import path

from . import import_views, supplier_views, views

app_name = "inventory"

urlpatterns = [
    path("", views.stock_list, name="stock"),
    path("imports/", import_views.import_list, name="import_list"),
    path("imports/add/", import_views.import_create, name="import_create"),
    path(
        "imports/<path:code>/edit/",
        import_views.import_update,
        name="import_update",
    ),
    path(
        "imports/<path:code>/confirm/",
        import_views.import_confirm,
        name="import_confirm",
    ),
    path(
        "imports/<path:code>/cancel/",
        import_views.import_cancel,
        name="import_cancel",
    ),
    path(
        "imports/<path:code>/",
        import_views.import_detail,
        name="import_detail",
    ),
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
