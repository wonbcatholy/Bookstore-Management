from django.contrib import admin
from .models import Sach, TacGia, TheLoai, NhaXuatBan


@admin.register(Sach)
class SachAdmin(admin.ModelAdmin):
    list_display = (
        "ma_sach",
        "ten_sach",
        "isbn",
        "nha_xuat_ban",
        "gia_ban_hien_hanh",
        "trang_thai_kinh_doanh",
    )

    search_fields = ("ma_sach", "ten_sach", "isbn")

    list_filter = (
        "trang_thai_kinh_doanh",
        "nha_xuat_ban",
    )


@admin.register(TacGia)
class TacGiaAdmin(admin.ModelAdmin):
    list_display = (
        "ma_tac_gia",
        "ten_tac_gia",
        "trang_thai_su_dung",
    )

    search_fields = ("ten_tac_gia",)


@admin.register(TheLoai)
class TheLoaiAdmin(admin.ModelAdmin):
    list_display = (
        "ma_the_loai",
        "ten_the_loai",
        "trang_thai_su_dung",
    )

    search_fields = ("ten_the_loai",)


@admin.register(NhaXuatBan)
class NhaXuatBanAdmin(admin.ModelAdmin):
    list_display = (
        "ma_nha_xuat_ban",
        "ten_nha_xuat_ban",
        "trang_thai_su_dung",
    )

    search_fields = ("ten_nha_xuat_ban",)