"""Mô hình kho và nhập hàng theo ERD v0.2: tồn kho (CN11), nhà cung cấp (CN09) và phiếu nhập (CN10)."""

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from apps.books.models import Sach


class TrangThaiHopTac(models.TextChoices):
    """Trạng thái hợp tác của nhà cung cấp (ERD v0.2 – nha_cung_cap)."""

    DANG_HOP_TAC = "DANG_HOP_TAC", "Đang hợp tác"
    NGUNG_HOP_TAC = "NGUNG_HOP_TAC", "Ngừng hợp tác"


class NhaCungCap(models.Model):
    """Nhà cung cấp sách (CN09) theo ERD v0.2 – bảng ``nha_cung_cap``."""

    ma_nha_cung_cap = models.CharField(
        "Mã nhà cung cấp",
        max_length=64,
        primary_key=True,
    )
    ten_nha_cung_cap = models.CharField(
        "Tên nhà cung cấp",
        max_length=255,
    )
    so_dien_thoai = models.CharField(
        "Số điện thoại",
        max_length=11,
    )
    dia_chi = models.CharField(
        "Địa chỉ",
        max_length=255,
    )
    email = models.EmailField(
        "Email",
        max_length=255,
        null=True,
        blank=True,
        default=None,
    )
    ma_so_thue = models.CharField(
        "Mã số thuế",
        max_length=64,
        null=True,
        blank=True,
        default=None,
    )
    trang_thai_hop_tac = models.CharField(
        "Trạng thái hợp tác",
        max_length=32,
        choices=TrangThaiHopTac.choices,
        default=TrangThaiHopTac.DANG_HOP_TAC,
    )

    class Meta:
        db_table = "nha_cung_cap"
        ordering = ("ma_nha_cung_cap",)
        verbose_name = "Nhà cung cấp"
        verbose_name_plural = "Nhà cung cấp"
        constraints = [
            models.UniqueConstraint(
                fields=("ma_so_thue",),
                condition=models.Q(ma_so_thue__isnull=False),
                name="unique_nha_cung_cap_ma_so_thue",
            ),
            models.CheckConstraint(
                condition=models.Q(ma_so_thue__isnull=True) | ~models.Q(ma_so_thue=""),
                name="check_nha_cung_cap_ma_so_thue_khong_rong",
            ),
            models.CheckConstraint(
                condition=models.Q(trang_thai_hop_tac__in=TrangThaiHopTac.values),
                name="check_nha_cung_cap_trang_thai_hop_tac",
            ),
        ]

    def clean(self):
        super().clean()
        if self.ten_nha_cung_cap is not None:
            self.ten_nha_cung_cap = self.ten_nha_cung_cap.strip()
        if self.dia_chi is not None:
            self.dia_chi = self.dia_chi.strip()
        if self.email is not None:
            self.email = self.email.strip() or None
        if self.ma_so_thue is not None:
            self.ma_so_thue = self.ma_so_thue.strip() or None

    def __str__(self):
        return f"{self.ma_nha_cung_cap} - {self.ten_nha_cung_cap}"


class TonKho(models.Model):
    """Số lượng tồn hiện tại của một sách.

    Mỗi sách có đúng một bản ghi tồn kho, ban đầu bằng 0 và không âm.
    Không cập nhật trực tiếp: chỉ thay đổi qua các hàm trong ``apps.inventory.services``.
    """

    sach = models.OneToOneField(
        Sach,
        on_delete=models.PROTECT,
        primary_key=True,
        db_column="ma_sach",
        related_name="ton_kho",
        verbose_name="Sách",
    )

    so_luong_ton = models.PositiveIntegerField(
        "Số lượng tồn",
        default=0,
        editable=False,
    )

    class Meta:
        db_table = "ton_kho"
        verbose_name = "Tồn kho"
        verbose_name_plural = "Tồn kho"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(so_luong_ton__gte=0),
                name="check_so_luong_ton_khong_am",
            ),
        ]

    def __str__(self):
        return f"{self.sach_id}: {self.so_luong_ton}"


class TrangThaiPhieuNhap(models.TextChoices):
    """Trạng thái xử lý của phiếu nhập sách (ERD v0.2 – phieu_nhap)."""

    NHAP = "NHAP", "Nháp"
    DA_XAC_NHAN = "DA_XAC_NHAN", "Đã xác nhận"
    DA_HUY = "DA_HUY", "Đã hủy"


class PhieuNhap(models.Model):
    """Phiếu nhập sách từ nhà cung cấp (CN10) theo ERD v0.2 – bảng ``phieu_nhap``."""

    ma_phieu_nhap = models.CharField(
        "Mã phiếu nhập",
        max_length=64,
        primary_key=True,
        editable=False,
    )
    ngay_tao = models.DateTimeField(
        "Thời gian lập",
        default=timezone.now,
        editable=False,
    )
    trang_thai = models.CharField(
        "Trạng thái",
        max_length=32,
        choices=TrangThaiPhieuNhap.choices,
        default=TrangThaiPhieuNhap.NHAP,
    )
    ghi_chu = models.TextField(
        "Ghi chú",
        null=True,
        blank=True,
        default=None,
    )
    tong_gia_tri = models.BigIntegerField(
        "Tổng giá trị",
        default=0,
        validators=[MinValueValidator(0)],
    )
    ngay_xac_nhan = models.DateTimeField(
        "Thời gian xác nhận",
        null=True,
        blank=True,
        default=None,
    )
    da_ap_dung_ton_kho = models.BooleanField(
        "Đã áp dụng tồn kho",
        default=False,
    )
    thoi_diem_huy = models.DateTimeField(
        "Thời điểm hủy",
        null=True,
        blank=True,
        default=None,
    )
    ly_do_huy = models.CharField(
        "Lý do hủy",
        max_length=255,
        null=True,
        blank=True,
        default=None,
    )
    ten_nha_cung_cap_da_ghi_nhan = models.CharField(
        "Tên nhà cung cấp đã ghi nhận",
        max_length=255,
        null=True,
        blank=True,
        default=None,
    )
    ma_nha_cung_cap = models.ForeignKey(
        NhaCungCap,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        default=None,
        db_column="ma_nha_cung_cap",
        related_name="phieu_nhap",
        verbose_name="Nhà cung cấp",
    )
    nguoi_lap = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        editable=False,
        related_name="phieu_nhap_da_lap",
        verbose_name="Người lập",
    )
    nguoi_huy = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        default=None,
        related_name="phieu_nhap_da_huy",
        verbose_name="Người hủy",
    )
    phien_ban = models.PositiveIntegerField(
        "Phiên bản",
        default=1,
        editable=False,
    )

    class Meta:
        db_table = "phieu_nhap"
        ordering = ("-ngay_tao", "-ma_phieu_nhap")
        verbose_name = "Phiếu nhập"
        verbose_name_plural = "Phiếu nhập"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(trang_thai__in=TrangThaiPhieuNhap.values),
                name="check_phieu_nhap_trang_thai",
            ),
            models.CheckConstraint(
                condition=models.Q(tong_gia_tri__gte=0),
                name="check_phieu_nhap_tong_gia_tri_khong_am",
            ),
            models.CheckConstraint(
                condition=models.Q(phien_ban__gte=1),
                name="check_phieu_nhap_phien_ban_duong",
            ),
        ]

    def __str__(self):
        return f"{self.ma_phieu_nhap} ({self.get_trang_thai_display()})"


class ChiTietPhieuNhap(models.Model):
    """Dòng sách chi tiết thuộc phiếu nhập (CN10) – bảng ``chi_tiet_phieu_nhap``."""

    id = models.BigAutoField(primary_key=True)
    ma_phieu_nhap = models.ForeignKey(
        PhieuNhap,
        on_delete=models.CASCADE,
        db_column="ma_phieu_nhap",
        related_name="chi_tiet",
        verbose_name="Phiếu nhập",
    )
    ma_sach = models.ForeignKey(
        Sach,
        on_delete=models.PROTECT,
        db_column="ma_sach",
        related_name="chi_tiet_phieu_nhap",
        verbose_name="Sách",
    )
    so_luong = models.IntegerField(
        "Số lượng",
        validators=[MinValueValidator(1)],
    )
    don_gia_nhap = models.BigIntegerField(
        "Đơn giá nhập",
        validators=[MinValueValidator(0)],
    )
    thanh_tien = models.BigIntegerField(
        "Thành tiền",
        default=0,
        validators=[MinValueValidator(0)],
    )
    ten_sach_da_ghi_nhan = models.CharField(
        "Tên sách đã ghi nhận",
        max_length=255,
    )

    class Meta:
        db_table = "chi_tiet_phieu_nhap"
        ordering = ("id",)
        verbose_name = "Chi tiết phiếu nhập"
        verbose_name_plural = "Chi tiết phiếu nhập"
        constraints = [
            models.UniqueConstraint(
                fields=("ma_phieu_nhap", "ma_sach"),
                name="unique_chi_tiet_phieu_nhap_sach",
            ),
            models.CheckConstraint(
                condition=models.Q(so_luong__gt=0),
                name="check_chi_tiet_phieu_nhap_so_luong_duong",
            ),
            models.CheckConstraint(
                condition=models.Q(don_gia_nhap__gte=0),
                name="check_chi_tiet_phieu_nhap_don_gia_khong_am",
            ),
            models.CheckConstraint(
                condition=models.Q(thanh_tien__gte=0),
                name="check_chi_tiet_phieu_nhap_thanh_tien_khong_am",
            ),
        ]

    def __str__(self):
        return f"{self.ma_phieu_nhap_id} - {self.ma_sach_id} ({self.so_luong})"

