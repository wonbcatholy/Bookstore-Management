from django.contrib import admin

from .models import NhaCungCap, TonKho


@admin.register(NhaCungCap)
class NhaCungCapAdmin(admin.ModelAdmin):
    """Quản trị nhà cung cấp (CN09); trạng thái chỉ đổi qua nghiệp vụ ứng dụng."""

    list_display = (
        "ma_nha_cung_cap",
        "ten_nha_cung_cap",
        "so_dien_thoai",
        "email",
        "ma_so_thue",
        "trang_thai_hop_tac",
    )
    list_filter = ("trang_thai_hop_tac",)
    search_fields = ("ma_nha_cung_cap", "ten_nha_cung_cap", "so_dien_thoai", "ma_so_thue")
    readonly_fields = ("trang_thai_hop_tac",)
    ordering = ("ma_nha_cung_cap",)

    def get_readonly_fields(self, request, obj=None):
        if obj is not None:
            return ("ma_nha_cung_cap", "trang_thai_hop_tac")
        return self.readonly_fields

    def save_model(self, request, obj, form, change):
        obj.email = (obj.email or "").strip() or None
        obj.ma_so_thue = (obj.ma_so_thue or "").strip() or None
        super().save_model(request, obj, form, change)


@admin.register(TonKho)
class TonKhoAdmin(admin.ModelAdmin):
    """Chỉ xem: tồn kho chỉ thay đổi qua nghiệp vụ nhập/bán/hoàn trả (CN11)."""

    list_display = ("sach", "so_luong_ton")
    search_fields = ("sach__ma_sach", "sach__ten_sach", "sach__isbn")
    list_select_related = ("sach",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
