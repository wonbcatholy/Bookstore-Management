"""Django admin registration for shared models."""

from django.contrib import admin

from .models import AuditLog, NhatKyThaoTac


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor", "action", "target")
    list_filter = ("action", "created_at")
    search_fields = ("target", "detail", "actor__username")
    readonly_fields = ("actor", "action", "target", "detail", "created_at")
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False


@admin.register(NhatKyThaoTac)
class NhatKyThaoTacAdmin(admin.ModelAdmin):
    """Read-only admin view for the shared audit log."""

    list_display = (
        "ma_nhat_ky",
        "thoi_diem",
        "loai_doi_tuong",
        "ma_doi_tuong",
        "hanh_dong",
        "tai_khoan",
        "ly_do",
    )
    list_filter = ("loai_doi_tuong", "hanh_dong")
    search_fields = ("ma_nhat_ky", "ma_doi_tuong", "ly_do", "tai_khoan__username")
    readonly_fields = (
        "ma_nhat_ky",
        "thoi_diem",
        "loai_doi_tuong",
        "ma_doi_tuong",
        "hanh_dong",
        "ly_do",
        "du_lieu_truoc",
        "du_lieu_sau",
        "tai_khoan",
    )
    ordering = ("-thoi_diem", "-ma_nhat_ky")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False
