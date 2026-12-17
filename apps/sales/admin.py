"""Django Admin cho hóa đơn/thanh toán: chỉ xem (CN14 AF-08 – không sửa/xóa trực tiếp)."""

from django.contrib import admin

from .models import ChiTietHoaDon, HoaDon, ThanhToan


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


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


@admin.register(HoaDon)
class HoaDonAdmin(ReadOnlyAdmin):
    list_display = ("ma_hoa_don", "ngay_lap", "nguoi_lap", "khach_hang", "tong_thanh_toan", "trang_thai_thanh_toan")
    list_filter = ("trang_thai_thanh_toan", "trang_thai_chung_tu")
    search_fields = ("ma_hoa_don", "khach_hang__ho_ten", "khach_hang__so_dien_thoai")
    inlines = (ChiTietHoaDonInline,)


@admin.register(ThanhToan)
class ThanhToanAdmin(ReadOnlyAdmin):
    list_display = ("ma_thanh_toan", "hoa_don", "phuong_thuc", "so_tien_thuc_thu", "tien_tra_lai", "thoi_diem")
    list_filter = ("phuong_thuc",)
