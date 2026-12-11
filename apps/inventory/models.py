"""Mô hình kho và nhập hàng theo ERD v0.2: tồn kho (CN11) và nhà cung cấp (CN09)."""

from django.db import models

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
