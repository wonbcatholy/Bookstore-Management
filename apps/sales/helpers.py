"""Shared role-scope and CSV safety helpers for ``apps.sales``."""

from decimal import Decimal

from django.core.exceptions import PermissionDenied

from apps.accounts.roles import ADMIN, SALES
from apps.common.context_processors import get_request_user_roles

from .models import HoaDon, ThanhToan

INVOICE_ROLES = frozenset({ADMIN, SALES})
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\uff1d", "\uff0b", "\uff0d", "\uff20")


def get_active_invoice_roles(request) -> set[str]:
    """Return recognized role names for an active authenticated user."""
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return set()
    return get_request_user_roles(request)


def invoice_scope_queryset(request, *, queryset=None):
    """Return ``HoaDon`` queryset restricted to ``request.user``'s sales role scope."""
    roles = get_active_invoice_roles(request)
    if not roles & INVOICE_ROLES:
        raise PermissionDenied("Bạn không có quyền truy cập chức năng hóa đơn.")
    base = queryset if queryset is not None else HoaDon.objects.select_related("khach_hang", "nguoi_lap")
    if ADMIN in roles:
        return base
    return base.filter(nguoi_lap=request.user)


def scope_related_to_invoice(request, queryset):
    """Filter a queryset with an ``hoa_don`` FK to invoices in ``request.user``'s scope."""
    allowed_invoices = invoice_scope_queryset(request, queryset=HoaDon.objects.all())
    if ADMIN in get_active_invoice_roles(request):
        return queryset
    return queryset.filter(hoa_don__in=allowed_invoices)


def payment_scope_queryset(request, *, queryset=None):
    """Return ``ThanhToan`` queryset restricted to invoices in ``request.user``'s scope."""
    base = queryset if queryset is not None else ThanhToan.objects.select_related("hoa_don", "hoa_don__nguoi_lap")
    return scope_related_to_invoice(request, base)


def has_scoped_invoice_view_permission(request, *, has_model_perm: bool, hoa_don_pk=None) -> bool:
    """Check whether ``request.user`` may view an invoice or payment record in admin."""
    roles = get_active_invoice_roles(request)
    if ADMIN in roles:
        return True
    if SALES not in roles or not has_model_perm:
        return False
    if hoa_don_pk is None:
        return True
    return invoice_scope_queryset(request, queryset=HoaDon.objects.filter(pk=hoa_don_pk)).exists()


def sanitize_csv_cell(value):
    """Prefix spreadsheet-formula text values with a single quote; keep numbers intact."""
    if value is None or (isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)):
        return value
    text = str(value)
    for ch in text:
        if ch in _CSV_FORMULA_PREFIXES:
            return f"'{text}"
        if not ch.isspace():
            break
    return text


def write_csv_row(writer, row) -> None:
    """Write a CSV row with spreadsheet formula neutralization applied to cells."""
    writer.writerow([sanitize_csv_cell(cell) for cell in row])
