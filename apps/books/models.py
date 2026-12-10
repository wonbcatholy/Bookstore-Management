from django.db import models
from django.db.models.functions import Lower, Trim
from django.core.validators import MinValueValidator


# ==============================
# TRẠNG THÁI
# ==============================

class TrangThaiSuDung(models.TextChoices):
    DANG_SU_DUNG = "DANG_SU_DUNG", "Đang sử dụng"
    NGUNG_SU_DUNG = "NGUNG_SU_DUNG", "Ngừng sử dụng"


class TrangThaiKinhDoanh(models.TextChoices):
    DANG_KINH_DOANH = "DANG_KINH_DOANH", "Đang kinh doanh"
    NGUNG_KINH_DOANH = "NGUNG_KINH_DOANH", "Ngừng kinh doanh"


# ==============================
# NHÀ XUẤT BẢN
# ==============================

class NhaXuatBan(models.Model):
    ma_nha_xuat_ban = models.CharField(
        max_length=64,
        primary_key=True
    )

    ten_nha_xuat_ban = models.CharField(max_length=255)

    trang_thai_su_dung = models.CharField(
        max_length=32,
        choices=TrangThaiSuDung.choices,
        default=TrangThaiSuDung.DANG_SU_DUNG
    )

    mo_ta = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "nha_xuat_ban"
        constraints = [
            models.UniqueConstraint(
                Lower(Trim("ten_nha_xuat_ban")),
                name="unique_ten_nha_xuat_ban"
            )
        ]

    def __str__(self):
        return self.ten_nha_xuat_ban


# ==============================
# TÁC GIẢ
# ==============================

class TacGia(models.Model):
    ma_tac_gia = models.CharField(
        max_length=64,
        primary_key=True
    )

    ten_tac_gia = models.CharField(max_length=255)

    trang_thai_su_dung = models.CharField(
        max_length=32,
        choices=TrangThaiSuDung.choices,
        default=TrangThaiSuDung.DANG_SU_DUNG
    )

    mo_ta = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "tac_gia"

    def __str__(self):
        return self.ten_tac_gia


# ==============================
# THỂ LOẠI
# ==============================

class TheLoai(models.Model):
    ma_the_loai = models.CharField(
        max_length=64,
        primary_key=True
    )

    ten_the_loai = models.CharField(max_length=255)

    trang_thai_su_dung = models.CharField(
        max_length=32,
        choices=TrangThaiSuDung.choices,
        default=TrangThaiSuDung.DANG_SU_DUNG
    )

    mo_ta = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "the_loai"
        constraints = [
            models.UniqueConstraint(
                Lower(Trim("ten_the_loai")),
                name="unique_ten_the_loai"
            )
        ]

    def __str__(self):
        return self.ten_the_loai


# ==============================
# SÁCH
# ==============================

class Sach(models.Model):
    ma_sach = models.CharField(
        max_length=64,
        primary_key=True
    )

    isbn = models.CharField(
        max_length=13,
        unique=True
    )

    ten_sach = models.CharField(max_length=255)

    nam_xuat_ban = models.IntegerField()

    gia_ban_hien_hanh = models.BigIntegerField(
        validators=[MinValueValidator(1)]
    )

    trang_thai_kinh_doanh = models.CharField(
        max_length=32,
        choices=TrangThaiKinhDoanh.choices,
        default=TrangThaiKinhDoanh.DANG_KINH_DOANH
    )

    mo_ta = models.TextField(null=True, blank=True)

    nha_xuat_ban = models.ForeignKey(
        NhaXuatBan,
        on_delete=models.PROTECT,
        db_column="ma_nha_xuat_ban",
        related_name="danh_sach_sach"
    )

    tac_gia = models.ManyToManyField(
        TacGia,
        through="SachTacGia",
        related_name="danh_sach_sach"
    )

    the_loai = models.ManyToManyField(
        TheLoai,
        through="SachTheLoai",
        related_name="danh_sach_sach"
    )

    class Meta:
        db_table = "sach"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(gia_ban_hien_hanh__gt=0),
                name="check_gia_ban_duong"
            )
        ]

    def __str__(self):
        return self.ten_sach


# ==============================
# SÁCH - TÁC GIẢ
# ==============================

class SachTacGia(models.Model):
    pk = models.CompositePrimaryKey(
        "sach_id",
        "tac_gia_id"
    )

    sach = models.ForeignKey(
        Sach,
        on_delete=models.CASCADE,
        db_column="ma_sach"
    )

    tac_gia = models.ForeignKey(
        TacGia,
        on_delete=models.PROTECT,
        db_column="ma_tac_gia"
    )

    class Meta:
        db_table = "sach_tac_gia"


# ==============================
# SÁCH - THỂ LOẠI
# ==============================

class SachTheLoai(models.Model):
    pk = models.CompositePrimaryKey(
        "sach_id",
        "the_loai_id"
    )

    sach = models.ForeignKey(
        Sach,
        on_delete=models.CASCADE,
        db_column="ma_sach"
    )

    the_loai = models.ForeignKey(
        TheLoai,
        on_delete=models.PROTECT,
        db_column="ma_the_loai"
    )

    class Meta:
        db_table = "sach_the_loai"