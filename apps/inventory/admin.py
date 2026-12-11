from django.contrib import admin

from .models import ChiTietPhieuNhap, NhaCungCap, PhieuNhap, TonKho


class _ViewOnlyImportAdminMixin:
    """Chặn mọi thao tác thêm/sửa/xóa trong Django admin kể cả với superuser."""

    actions = None

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(NhaCungCap)
class NhaCungCapAdmin(admin.ModelAdmin):
    """Chỉ xem: mọi thao tác thêm/sửa/xóa nhà cung cấp đi qua nghiệp vụ CN09."""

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
    ordering = ("ma_nha_cung_cap",)
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ChiTietPhieuNhapInline(_ViewOnlyImportAdminMixin, admin.TabularInline):
    """Hiển thị chỉ đọc các dòng sách thuộc phiếu nhập."""

    model = ChiTietPhieuNhap
    extra = 0
    can_delete = False
    fields = (
        "ma_sach",
        "ten_sach_da_ghi_nhan",
        "so_luong",
        "don_gia_nhap",
        "thanh_tien",
    )
    readonly_fields = fields


@admin.register(PhieuNhap)
class PhieuNhapAdmin(_ViewOnlyImportAdminMixin, admin.ModelAdmin):
    """Chỉ xem: mọi thao tác lập/sửa/xác nhận/hủy phiếu nhập đi qua nghiệp vụ CN10."""

    list_display = (
        "ma_phieu_nhap",
        "ma_nha_cung_cap",
        "ngay_tao",
        "nguoi_lap",
        "tong_gia_tri",
        "trang_thai",
        "da_ap_dung_ton_kho",
    )
    list_filter = ("trang_thai", "da_ap_dung_ton_kho")
    search_fields = (
        "ma_phieu_nhap",
        "ten_nha_cung_cap_da_ghi_nhan",
        "ma_nha_cung_cap__ten_nha_cung_cap",
        "nguoi_lap__username",
    )
    list_select_related = ("ma_nha_cung_cap", "nguoi_lap", "nguoi_huy")
    ordering = ("-ngay_tao", "-ma_phieu_nhap")
    readonly_fields = (
        "ma_phieu_nhap",
        "ngay_tao",
        "trang_thai",
        "ma_nha_cung_cap",
        "ten_nha_cung_cap_da_ghi_nhan",
        "nguoi_lap",
        "ghi_chu",
        "tong_gia_tri",
        "ngay_xac_nhan",
        "da_ap_dung_ton_kho",
        "thoi_diem_huy",
        "nguoi_huy",
        "ly_do_huy",
        "phien_ban",
    )
    inlines = (ChiTietPhieuNhapInline,)


@admin.register(ChiTietPhieuNhap)
class ChiTietPhieuNhapAdmin(_ViewOnlyImportAdminMixin, admin.ModelAdmin):
    """Chỉ xem: chi tiết phiếu nhập chỉ thay đổi qua nghiệp vụ CN10."""

    list_display = (
        "id",
        "ma_phieu_nhap",
        "ma_sach",
        "ten_sach_da_ghi_nhan",
        "so_luong",
        "don_gia_nhap",
        "thanh_tien",
    )
    search_fields = (
        "ma_phieu_nhap__ma_phieu_nhap",
        "ma_sach__ma_sach",
        "ten_sach_da_ghi_nhan",
    )
    list_select_related = ("ma_phieu_nhap", "ma_sach")
    ordering = ("-id",)
    readonly_fields = (
        "id",
        "ma_phieu_nhap",
        "ma_sach",
        "ten_sach_da_ghi_nhan",
        "so_luong",
        "don_gia_nhap",
        "thanh_tien",
    )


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
