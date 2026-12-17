"""Namespaced URL routes cho hóa đơn (CN14) và thanh toán (CN16)."""

from django.urls import path

from . import views

app_name = "sales"

urlpatterns = [
    path("invoices/", views.invoice_list, name="invoice_list"),
    path("invoices/<str:ma_hoa_don>/", views.invoice_detail, name="invoice_detail"),
    path("invoices/<str:ma_hoa_don>/print/", views.invoice_print, name="invoice_print"),
    path("invoices/<str:ma_hoa_don>/export/", views.invoice_export, name="invoice_export"),
    path("invoices/<str:ma_hoa_don>/payment/", views.invoice_payment, name="invoice_payment"),
]
