from django.contrib import admin

from .models import KhachHang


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
