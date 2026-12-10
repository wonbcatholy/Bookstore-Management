from django.contrib import admin

from .models import TonKho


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
