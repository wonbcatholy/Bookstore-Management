"""Namespaced URL routes cho bán hàng tại quầy (CN15), hóa đơn (CN14) và thanh toán (CN16)."""

from django.urls import path

from . import pos_views, views, return_views

app_name = "sales"

urlpatterns = [
    path("returns/", return_views.return_list, name="return_list"),
    path("returns/new/<str:ma_hoa_don>/", return_views.return_form, name="return_create"),
    path("returns/<int:pk>/edit/", return_views.return_form, name="return_edit"),
    path("returns/<int:pk>/", return_views.return_detail, name="return_detail"),
    path("pos/manage/", pos_views.cart_list, name="cart_list"),
    path("pos/", pos_views.pos, name="pos"),
    path("pos/<int:cart_id>/", pos_views.pos, name="manage_cart"),
    path("pos/<int:cart_id>/invoice-preview/", pos_views.invoice_preview, name="invoice_preview"),
    path("invoices/<str:ma_hoa_don>/draft/", views.invoice_draft_action, name="invoice_draft_action"),
    path("invoices/", views.invoice_list, name="invoice_list"),
    path("invoices/<str:ma_hoa_don>/", views.invoice_detail, name="invoice_detail"),
    path("invoices/<str:ma_hoa_don>/print/", views.invoice_print, name="invoice_print"),
    path("invoices/<str:ma_hoa_don>/export/", views.invoice_export, name="invoice_export"),
    path("invoices/<str:ma_hoa_don>/payment/", views.invoice_payment, name="invoice_payment"),
]
