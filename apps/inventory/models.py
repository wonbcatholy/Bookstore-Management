"""Mô hình tồn kho (CN11) theo ERD v0.2 mục 7.3 – bảng ton_kho."""

from django.db import models

from apps.books.models import Sach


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
