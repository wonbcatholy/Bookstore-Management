"""Django Admin cho hóa đơn/thanh toán: chỉ xem và tuân thủ phạm vi vai trò CN14."""

from django.contrib import admin
from django.core.exceptions import PermissionDenied

from apps.accounts.roles import ADMIN, SALES

from .helpers import (
    get_active_invoice_roles,
    has_scoped_invoice_view_permission,
    invoice_scope_queryset,
    payment_scope_queryset,
    scope_related_to_invoice,
)
from .models import ChiTietHoaDon, HoaDon, ThanhToan


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ScopedSalesAdmin(ReadOnlyAdmin):
    """Dùng chung phạm vi vai trò của CN14 cho các ModelAdmin hóa đơn/thanh toán."""

    def get_scoped_queryset(self, request, queryset):
        raise NotImplementedError

    def get_hoa_don_pk(self, obj):
        raise NotImplementedError

    def has_module_permission(self, request):
        roles = get_active_invoice_roles(request)
        if ADMIN in roles:
            return True
        if SALES in roles:
            return super().has_module_permission(request)
        return False

    def has_view_permission(self, request, obj=None):
        return has_scoped_invoice_view_permission(
            request,
            has_model_perm=super().has_view_permission(request, obj),
            hoa_don_pk=self.get_hoa_don_pk(obj) if obj is not None else None,
        )

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        try:
            return self.get_scoped_queryset(request, qs)
        except PermissionDenied:
            return qs.none()

    def history_view(self, request, object_id, extra_context=None):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        return super().history_view(request, object_id, extra_context=extra_context)


class ChiTietHoaDonInline(admin.TabularInline):
    model = ChiTietHoaDon
    extra = 0
    can_delete = False
    readonly_fields = ("sach", "ten_sach_da_ghi_nhan", "so_luong", "don_gia_da_ghi_nhan", "thanh_tien")
    fields = readonly_fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return has_scoped_invoice_view_permission(
            request,
            has_model_perm=super().has_view_permission(request, obj),
            hoa_don_pk=obj.pk if obj is not None else None,
        )

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        try:
            return scope_related_to_invoice(request, qs)
        except PermissionDenied:
            return qs.none()


@admin.register(HoaDon)
class HoaDonAdmin(ScopedSalesAdmin):
    list_display = ("ma_hoa_don", "ngay_lap", "nguoi_lap", "khach_hang", "tong_thanh_toan", "trang_thai_thanh_toan")
    list_filter = ("trang_thai_thanh_toan", "trang_thai_chung_tu")
    search_fields = ("ma_hoa_don", "khach_hang__ho_ten", "khach_hang__so_dien_thoai")
    inlines = (ChiTietHoaDonInline,)

    def get_hoa_don_pk(self, obj):
        return obj.pk

    def get_scoped_queryset(self, request, queryset):
        return invoice_scope_queryset(request, queryset=queryset.select_related("khach_hang", "nguoi_lap"))


@admin.register(ThanhToan)
class ThanhToanAdmin(ScopedSalesAdmin):
    list_display = ("ma_thanh_toan", "hoa_don", "phuong_thuc", "so_tien_thuc_thu", "tien_tra_lai", "thoi_diem")
    list_filter = ("phuong_thuc",)

    def get_hoa_don_pk(self, obj):
        return obj.hoa_don_id

    def get_scoped_queryset(self, request, queryset):
        return payment_scope_queryset(request, queryset=queryset.select_related("hoa_don", "hoa_don__nguoi_lap"))
