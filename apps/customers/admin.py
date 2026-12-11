from django.contrib import admin

from .models import KhachHang, LichSuDiem


@admin.register(KhachHang)
class KhachHangAdmin(admin.ModelAdmin):
    list_display = (
        "ma_khach_hang",
        "ho_ten",
        "so_dien_thoai",
        "email",
        "trang_thai",
        "diem_hien_tai",
    )
    search_fields = ("ma_khach_hang", "ho_ten", "so_dien_thoai", "email")
    list_filter = ("trang_thai",)
    # Điểm do CN13 quản lý qua giao dịch, không sửa trực tiếp.
    readonly_fields = ("ma_khach_hang", "diem_hien_tai")


@admin.register(LichSuDiem)
class LichSuDiemAdmin(admin.ModelAdmin):
    """Chỉ xem: lịch sử điểm bất biến, chỉ ghi qua apps.customers.services."""

    list_display = (
        "ma_lich_su_diem",
        "khach_hang",
        "thoi_diem",
        "loai_phat_sinh",
        "so_diem_thay_doi",
        "diem_sau",
        "nguon_phat_sinh",
        "ma_nguon_phat_sinh",
    )
    list_filter = ("loai_phat_sinh", "nguon_phat_sinh")
    search_fields = ("khach_hang__ma_khach_hang", "khach_hang__ho_ten", "ma_nguon_phat_sinh")
    list_select_related = ("khach_hang",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
