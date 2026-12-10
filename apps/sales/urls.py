"""Namespaced URL routes for sales management."""

from django.urls import path

from . import views

app_name = "sales"

urlpatterns = [
    path("pos/manage/", views.cart_list, name="cart_list"),
    path("pos/", views.pos, name="pos"),
    path("pos/<int:cart_id>/", views.pos, name="manage_cart"),
    path("pos/<int:cart_id>/invoice-preview/", views.invoice_preview, name="invoice_preview"),
]
