"""Mô hình dữ liệu khách hàng (CN12) theo ERD v0.2 mục 7.4 – bảng khach_hang."""

import re

from django.core.validators import RegexValidator
from django.db import models, transaction

MA_KHACH_HANG_PREFIX = "KH"
MA_KHACH_HANG_DO_DAI_SO = 4

so_dien_thoai_validator = RegexValidator(
    regex=r"^0\d{9,10}$",
    message="Số điện thoại phải gồm 10–11 chữ số và bắt đầu bằng số 0.",
)


class TrangThaiKhachHang(models.TextChoices):
    DANG_HOAT_DONG = "DANG_HOAT_DONG", "Đang hoạt động"
    NGUNG_HOAT_DONG = "NGUNG_HOAT_DONG", "Ngừng hoạt động"


class KhachHang(models.Model):
    ma_khach_hang = models.CharField(
        "Mã khách hàng",
        max_length=64,
        primary_key=True,
        editable=False,
    )

    ho_ten = models.CharField("Họ tên", max_length=255)

    so_dien_thoai = models.CharField(
        "Số điện thoại",
        max_length=11,
        unique=True,
        validators=[so_dien_thoai_validator],
        error_messages={"unique": "Số điện thoại đã thuộc về một hồ sơ khách hàng khác."},
    )

    trang_thai = models.CharField(
        "Trạng thái",
        max_length=32,
        choices=TrangThaiKhachHang.choices,
        default=TrangThaiKhachHang.DANG_HOAT_DONG,
    )

    # Điểm chỉ thay đổi qua giao dịch hợp lệ (CN13), không sửa trực tiếp ở CN12.
    diem_hien_tai = models.PositiveIntegerField(
        "Điểm hiện tại",
        default=0,
        editable=False,
    )

    email = models.EmailField("Email", max_length=255, null=True, blank=True)

    ly_do_ngung_hoat_dong = models.CharField(
        "Lý do ngừng hoạt động",
        max_length=255,
        null=True,
        blank=True,
    )

    class Meta:
        db_table = "khach_hang"
        ordering = ["ma_khach_hang"]
        verbose_name = "Khách hàng"
        verbose_name_plural = "Khách hàng"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(diem_hien_tai__gte=0),
                name="check_diem_khach_hang_khong_am",
            ),
            models.CheckConstraint(
                condition=models.Q(trang_thai__in=TrangThaiKhachHang.values),
                name="check_trang_thai_khach_hang",
            ),
        ]

    def __str__(self):
        return f"{self.ma_khach_hang} - {self.ho_ten}"

    @property
    def dang_hoat_dong(self) -> bool:
        return self.trang_thai == TrangThaiKhachHang.DANG_HOAT_DONG

    @classmethod
    def sinh_ma_khach_hang(cls) -> str:
        """Sinh mã kế tiếp dạng KH0001 dựa trên số lớn nhất hiện có."""
        pattern = re.compile(rf"^{MA_KHACH_HANG_PREFIX}(\d+)$")
        so_lon_nhat = 0
        for ma in cls.objects.filter(
            ma_khach_hang__startswith=MA_KHACH_HANG_PREFIX
        ).values_list("ma_khach_hang", flat=True):
            match = pattern.match(ma)
            if match:
                so_lon_nhat = max(so_lon_nhat, int(match.group(1)))
        return f"{MA_KHACH_HANG_PREFIX}{so_lon_nhat + 1:0{MA_KHACH_HANG_DO_DAI_SO}d}"

    def save(self, *args, **kwargs):
        if self.ma_khach_hang:
            return super().save(*args, **kwargs)
        kwargs["force_insert"] = True
        try:
            with transaction.atomic():
                self.ma_khach_hang = self.sinh_ma_khach_hang()
                return super().save(*args, **kwargs)
        except Exception:
            # Lưu thất bại: trả mã về rỗng để lần lưu sau sinh lại mã mới.
            self.ma_khach_hang = ""
            raise
