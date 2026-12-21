"""Mô hình khách hàng (CN12) và lịch sử điểm (CN13) theo ERD v0.2 mục 7.4."""

import re
import uuid

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone

from apps.common.db import giao_dich_ghi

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
            # Giữ khóa ghi trước khi đọc mã lớn nhất, để nhiều người thêm khách
            # cùng lúc được xếp hàng thay vì lỗi "database is locked".
            with giao_dich_ghi(KhachHang):
                self.ma_khach_hang = self.sinh_ma_khach_hang()
                return super().save(*args, **kwargs)
        except Exception:
            # Lưu thất bại: trả mã về rỗng để lần lưu sau sinh lại mã mới.
            self.ma_khach_hang = ""
            raise


class LoaiPhatSinhDiem(models.TextChoices):
    CONG = "CONG", "Cộng điểm"
    TRU = "TRU", "Trừ điểm"
    DIEU_CHINH = "DIEU_CHINH", "Điều chỉnh"


class NguonPhatSinhDiem(models.TextChoices):
    HOA_DON = "HOA_DON", "Hóa đơn bán hàng"
    HUY_HOAN_TRA = "HUY_HOAN_TRA", "Hủy / hoàn trả"
    DIEM_DAU_KY = "DIEM_DAU_KY", "Điểm đầu kỳ (chuyển đổi dữ liệu)"


class LichSuDiem(models.Model):
    """Phát sinh điểm có nguồn (CN13) theo ERD v0.2 mục 7.4 – bảng lich_su_diem.

    Chỉ tạo qua ``apps.customers.services.ghi_nhan_diem``. FK ``ma_hoa_don`` được
    gán khi thanh toán (S8-T04); FK ``ma_yeu_cau`` bổ sung khi có bảng
    ``yeu_cau_huy_hoan_tra`` (CN17). Nguồn luôn được lưu qua
    ``nguon_phat_sinh`` + ``ma_nguon_phat_sinh`` (tham chiếu logic, ERD 6.3).
    """

    ma_lich_su_diem = models.CharField(
        "Mã lịch sử điểm", max_length=64, primary_key=True, editable=False
    )
    thoi_diem = models.DateTimeField("Thời điểm", default=timezone.now)
    so_diem_thay_doi = models.IntegerField("Số điểm thay đổi")
    loai_phat_sinh = models.CharField(
        "Loại phát sinh", max_length=32, choices=LoaiPhatSinhDiem.choices
    )
    nguon_phat_sinh = models.CharField(
        "Nguồn phát sinh", max_length=255, choices=NguonPhatSinhDiem.choices
    )
    ma_nguon_phat_sinh = models.CharField("Mã giao dịch nguồn", max_length=64)
    diem_truoc = models.IntegerField("Điểm trước")
    diem_sau = models.IntegerField("Điểm sau")
    ma_khoa_chong_trung = models.CharField(
        "Khóa chống trùng", max_length=64, unique=True
    )
    tham_so_diem_ap_dung = models.IntegerField("Tham số điểm áp dụng")
    ly_do = models.CharField("Lý do", max_length=255, null=True, blank=True)
    khach_hang = models.ForeignKey(
        KhachHang,
        on_delete=models.PROTECT,
        db_column="ma_khach_hang",
        related_name="lich_su_diem",
        verbose_name="Khách hàng",
    )
    tai_khoan = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        db_column="ma_tai_khoan",
        related_name="lich_su_diem_da_ghi",
        verbose_name="Người thực hiện",
    )
    hoa_don = models.ForeignKey(
        "sales.HoaDon",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        db_column="ma_hoa_don",
        related_name="lich_su_diem",
        verbose_name="Hóa đơn",
    )

    class Meta:
        db_table = "lich_su_diem"
        ordering = ["-thoi_diem", "-ma_lich_su_diem"]
        verbose_name = "Lịch sử điểm"
        verbose_name_plural = "Lịch sử điểm"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(diem_sau=models.F("diem_truoc") + models.F("so_diem_thay_doi")),
                name="check_lich_su_diem_cong_thuc",
            ),
            models.CheckConstraint(
                condition=models.Q(diem_truoc__gte=0, diem_sau__gte=0),
                name="check_lich_su_diem_khong_am",
            ),
            models.CheckConstraint(
                condition=~models.Q(so_diem_thay_doi=0),
                name="check_lich_su_diem_khac_khong",
            ),
            models.CheckConstraint(
                condition=models.Q(loai_phat_sinh__in=LoaiPhatSinhDiem.values),
                name="check_lich_su_diem_loai",
            ),
        ]

    def __str__(self):
        return f"{self.ma_lich_su_diem} ({self.khach_hang_id}: {self.so_diem_thay_doi:+d})"

    def save(self, *args, **kwargs):
        if not self.ma_lich_su_diem:
            self.ma_lich_su_diem = f"LD{timezone.now():%Y%m%d%H%M%S}{uuid.uuid4().hex[:8].upper()}"
        super().save(*args, **kwargs)
