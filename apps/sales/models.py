"""Hóa đơn bán hàng (CN14), giỏ hàng tại quầy (CN15) và thanh toán (CN16) theo ERD v0.2 mục 7.5.

Bảng ``hoa_don``, ``chi_tiet_hoa_don``, ``thanh_toan``, ``gio_hang``,
``chi_tiet_gio_hang``. Chỉ tạo/cập nhật hóa đơn và thanh toán qua
``apps.sales.services`` (``lap_hoa_don``, ``ghi_nhan_thanh_toan``); không sửa
trực tiếp hóa đơn đã xác nhận (CN14 AF-08).

``HoaDon.ma_gio_hang`` lưu mã giao dịch nguồn (UNIQUE, với giỏ hàng tại quầy là
``POS-CART-<cart.pk>`` qua ``Cart.invoice_source_id`` để không trùng mã số thuần
của hóa đơn có sẵn) để chống lập hóa đơn trùng (CN14 AF-06).
"""

import re

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils import timezone

MA_HOA_DON_PREFIX = "HD"
MA_HOA_DON_DO_DAI_SO = 4
POS_CART_SOURCE_PREFIX = "POS-CART-"


class TrangThaiChungTu(models.TextChoices):
    NHAP = "NHAP", "Nháp"
    DA_XAC_NHAN = "DA_XAC_NHAN", "Đã xác nhận"
    DA_HUY = "DA_HUY", "Đã hủy"


class TrangThaiThanhToan(models.TextChoices):
    CHUA_THANH_TOAN = "CHUA_THANH_TOAN", "Chưa thanh toán"
    PAID = "PAID", "Đã thanh toán"


class PhuongThucThanhToan(models.TextChoices):
    TIEN_MAT = "TIEN_MAT", "Tiền mặt"
    CHUYEN_KHOAN = "CHUYEN_KHOAN", "Chuyển khoản"


class HoaDon(models.Model):
    ma_hoa_don = models.CharField("Mã hóa đơn", max_length=64, primary_key=True, editable=False)
    ngay_lap = models.DateTimeField("Thời gian lập", default=timezone.now, editable=False)
    trang_thai_chung_tu = models.CharField(
        "Trạng thái chứng từ",
        max_length=32,
        choices=TrangThaiChungTu.choices,
        default=TrangThaiChungTu.DA_XAC_NHAN,
    )
    trang_thai_thanh_toan = models.CharField(
        "Trạng thái thanh toán",
        max_length=32,
        choices=TrangThaiThanhToan.choices,
        default=TrangThaiThanhToan.CHUA_THANH_TOAN,
    )
    tong_tien_hang = models.BigIntegerField("Tổng tiền hàng", validators=[MinValueValidator(0)])
    tong_giam_gia = models.BigIntegerField("Tổng giảm giá", default=0, validators=[MinValueValidator(0)])
    tong_thanh_toan = models.BigIntegerField("Tổng thanh toán", validators=[MinValueValidator(0)])
    thong_tin_mau_in_da_ghi_nhan = models.TextField("Thông tin mẫu in đã ghi nhận", blank=True, default="")
    ma_gio_hang = models.CharField("Mã giỏ hàng / giao dịch nguồn", max_length=64, unique=True)
    # Đề xuất kỹ thuật (ERD: gio_hang.tham_so_diem_da_chot): số tiền cho 1 điểm
    # chốt tại lúc tạo giao dịch; NULL = không tích điểm cho hóa đơn này.
    tham_so_diem_da_chot = models.PositiveIntegerField(
        "Tham số điểm đã chốt", null=True, blank=True, validators=[MinValueValidator(1)]
    )
    nguoi_lap = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        editable=False,
        related_name="hoa_don_da_lap",
        verbose_name="Nhân viên lập",
    )
    khach_hang = models.ForeignKey(
        "customers.KhachHang",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        db_column="ma_khach_hang",
        related_name="hoa_don",
        verbose_name="Khách hàng",
    )

    class Meta:
        db_table = "hoa_don"
        ordering = ("-ngay_lap", "-ma_hoa_don")
        verbose_name = "Hóa đơn"
        verbose_name_plural = "Hóa đơn"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(trang_thai_chung_tu__in=TrangThaiChungTu.values),
                name="check_hoa_don_trang_thai_chung_tu",
            ),
            models.CheckConstraint(
                condition=models.Q(trang_thai_thanh_toan__in=TrangThaiThanhToan.values),
                name="check_hoa_don_trang_thai_thanh_toan",
            ),
            models.CheckConstraint(
                condition=models.Q(tong_tien_hang__gte=0, tong_giam_gia__gte=0),
                name="check_hoa_don_tien_khong_am",
            ),
            models.CheckConstraint(
                condition=models.Q(tong_thanh_toan=models.F("tong_tien_hang") - models.F("tong_giam_gia")),
                name="check_hoa_don_tong_thanh_toan",
            ),
        ]

    def __str__(self):
        return f"{self.ma_hoa_don} ({self.get_trang_thai_thanh_toan_display()})"

    @property
    def da_thanh_toan(self) -> bool:
        return self.trang_thai_thanh_toan == TrangThaiThanhToan.PAID

    @property
    def cho_thanh_toan(self) -> bool:
        return (
            self.trang_thai_chung_tu == TrangThaiChungTu.DA_XAC_NHAN
            and self.trang_thai_thanh_toan == TrangThaiThanhToan.CHUA_THANH_TOAN
        )

    @classmethod
    def sinh_ma_hoa_don(cls, ngay=None) -> str:
        """Mã dạng HD<yyyymmdd><4 số> tăng dần theo ngày lập, ví dụ HD202612170001.

        Chỉ đọc mã lớn nhất hiện có, không giữ chỗ: bên gọi phải sinh mã và INSERT
        trong cùng transaction đang giữ khóa ghi (xem ``services._giu_khoa_ghi_sqlite``)
        và xử lý trùng khóa chính, nếu không hai giao dịch song song có thể nhận cùng mã.
        """
        ngay = ngay or timezone.localdate()
        prefix = f"{MA_HOA_DON_PREFIX}{ngay:%Y%m%d}"
        pattern = re.compile(rf"^{prefix}(\d+)$")
        so_lon_nhat = 0
        for ma in cls.objects.filter(ma_hoa_don__startswith=prefix).values_list("ma_hoa_don", flat=True):
            match = pattern.match(ma)
            if match:
                so_lon_nhat = max(so_lon_nhat, int(match.group(1)))
        return f"{prefix}{so_lon_nhat + 1:0{MA_HOA_DON_DO_DAI_SO}d}"


class ChiTietHoaDon(models.Model):
    """Dòng hóa đơn – snapshot tên sách và đơn giá tại lúc lập (CN14 BF-03)."""

    id = models.BigAutoField(primary_key=True)
    hoa_don = models.ForeignKey(
        HoaDon,
        on_delete=models.CASCADE,
        db_column="ma_hoa_don",
        related_name="chi_tiet",
        verbose_name="Hóa đơn",
    )
    sach = models.ForeignKey(
        "books.Sach",
        on_delete=models.PROTECT,
        db_column="ma_sach",
        related_name="chi_tiet_hoa_don",
        verbose_name="Sách",
    )
    so_luong = models.PositiveIntegerField("Số lượng", validators=[MinValueValidator(1)])
    don_gia_da_ghi_nhan = models.BigIntegerField("Đơn giá", validators=[MinValueValidator(1)])
    ten_sach_da_ghi_nhan = models.CharField("Tên sách", max_length=255)
    thanh_tien = models.BigIntegerField("Thành tiền", validators=[MinValueValidator(0)])
    giam_gia_phan_bo = models.BigIntegerField("Giảm giá phân bổ", default=0, validators=[MinValueValidator(0)])
    so_tien_thuc_tra = models.BigIntegerField("Tiền thực trả", validators=[MinValueValidator(0)])

    class Meta:
        db_table = "chi_tiet_hoa_don"
        ordering = ("id",)
        verbose_name = "Chi tiết hóa đơn"
        verbose_name_plural = "Chi tiết hóa đơn"
        constraints = [
            models.UniqueConstraint(fields=("hoa_don", "sach"), name="unique_sach_moi_hoa_don"),
            models.CheckConstraint(condition=models.Q(so_luong__gt=0), name="check_chi_tiet_hoa_don_so_luong"),
            models.CheckConstraint(
                condition=models.Q(don_gia_da_ghi_nhan__gt=0), name="check_chi_tiet_hoa_don_don_gia"
            ),
            models.CheckConstraint(
                condition=models.Q(thanh_tien=models.F("so_luong") * models.F("don_gia_da_ghi_nhan")),
                name="check_chi_tiet_hoa_don_thanh_tien",
            ),
            models.CheckConstraint(
                condition=models.Q(so_tien_thuc_tra=models.F("thanh_tien") - models.F("giam_gia_phan_bo")),
                name="check_chi_tiet_hoa_don_thuc_tra",
            ),
        ]

    def __str__(self):
        return f"{self.hoa_don_id} · {self.ten_sach_da_ghi_nhan} × {self.so_luong}"


class ThanhToan(models.Model):
    """Thanh toán thành công – tối đa một bản ghi cho mỗi hóa đơn (CN16)."""

    ma_thanh_toan = models.CharField("Mã thanh toán", max_length=64, primary_key=True, editable=False)
    hoa_don = models.OneToOneField(
        HoaDon,
        on_delete=models.PROTECT,
        db_column="ma_hoa_don",
        related_name="thanh_toan",
        verbose_name="Hóa đơn",
    )
    phuong_thuc = models.CharField("Phương thức", max_length=32, choices=PhuongThucThanhToan.choices)
    so_tien_khach_tra = models.BigIntegerField("Số tiền khách trả", validators=[MinValueValidator(1)])
    so_tien_thuc_thu = models.BigIntegerField("Số tiền thực thu", validators=[MinValueValidator(0)])
    tien_tra_lai = models.BigIntegerField("Tiền trả lại", default=0, validators=[MinValueValidator(0)])
    thoi_diem = models.DateTimeField("Thời điểm", default=timezone.now, editable=False)
    nguoi_thu = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        editable=False,
        related_name="thanh_toan_da_thu",
        verbose_name="Người ghi nhận",
    )

    class Meta:
        db_table = "thanh_toan"
        ordering = ("-thoi_diem",)
        verbose_name = "Thanh toán"
        verbose_name_plural = "Thanh toán"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(phuong_thuc__in=PhuongThucThanhToan.values),
                name="check_thanh_toan_phuong_thuc",
            ),
            models.CheckConstraint(
                condition=models.Q(so_tien_khach_tra__gt=0, tien_tra_lai__gte=0),
                name="check_thanh_toan_so_tien",
            ),
            models.CheckConstraint(
                condition=models.Q(so_tien_khach_tra=models.F("so_tien_thuc_thu") + models.F("tien_tra_lai")),
                name="check_thanh_toan_tien_tra_lai",
            ),
            models.CheckConstraint(
                condition=models.Q(phuong_thuc="TIEN_MAT") | models.Q(tien_tra_lai=0),
                name="check_thanh_toan_chuyen_khoan_khong_tra_lai",
            ),
        ]

    def __str__(self):
        return f"{self.ma_thanh_toan} - {self.hoa_don_id}"


class Cart(models.Model):
    """Giỏ hàng bán tại quầy (CN15) gắn với thu ngân và phiên làm việc."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    session = models.ForeignKey(Session, on_delete=models.SET_NULL, null=True)
    customer = models.ForeignKey(
        "customers.KhachHang", on_delete=models.PROTECT, null=True, blank=True
    )
    config_snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    converted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "gio_hang"
        constraints = [
            models.UniqueConstraint(
                fields=("owner", "session"),
                condition=models.Q(converted_at__isnull=True),
                name="one_open_cart_per_owner_session",
            ),
        ]

    def __str__(self):
        return f"Giỏ #{self.pk}"

    @property
    def invoice_source_id(self) -> str:
        """Mã giao dịch nguồn lưu ở ``HoaDon.ma_gio_hang``, tách biệt với mã số thuần."""
        return f"{POS_CART_SOURCE_PREFIX}{self.pk}"


class CartLine(models.Model):
    """Dòng sách trong giỏ hàng tại quầy (CN15)."""

    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name="lines")
    book = models.ForeignKey("books.Sach", on_delete=models.PROTECT)
    book_title = models.CharField(max_length=255)
    quantity = models.PositiveIntegerField()
    unit_price = models.PositiveBigIntegerField()

    class Meta:
        db_table = "chi_tiet_gio_hang"
        ordering = ("pk",)
        constraints = [
            models.UniqueConstraint(fields=("cart", "book"), name="unique_book_per_cart"),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="cart_line_positive_quantity"
            ),
            models.CheckConstraint(
                condition=models.Q(unit_price__gt=0), name="cart_line_positive_price"
            ),
        ]

    def __str__(self):
        return f"Giỏ #{self.cart_id} · {self.book_title} × {self.quantity}"

    @property
    def subtotal(self):
        return self.unit_price * self.quantity


@receiver(pre_delete, sender=Session)
def remove_open_carts(sender, instance, using, **kwargs):
    # Django clears expired sessions via clearsessions and deletes the session at logout.
    Cart.objects.using(using).filter(
        session_id=instance.pk, converted_at__isnull=True
    ).delete()


class YeuCauHuyHoanTra(models.Model):
    class Loai(models.TextChoices):
        HUY = 'HUY', 'Hủy hóa đơn'
        HOAN_TRA = 'HOAN_TRA', 'Hoàn trả'

    class TrangThai(models.TextChoices):
        CHO = 'CHO', 'Chờ xử lý'
        HOAN_TAT = 'HOAN_TAT', 'Đã hoàn tất'
        TU_CHOI = 'TU_CHOI', 'Đã từ chối'

    hoa_don = models.ForeignKey(HoaDon, on_delete=models.PROTECT, related_name='yeu_cau_huy_hoan_tra')
    loai = models.CharField(max_length=16, choices=Loai.choices)
    trang_thai = models.CharField(max_length=16, choices=TrangThai.choices, default=TrangThai.CHO)
    ly_do = models.TextField()
    ly_do_tu_choi = models.TextField(blank=True)
    nguoi_tao = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='yeu_cau_da_tao')
    nguoi_xu_ly = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='yeu_cau_da_xu_ly')
    ngay_tao = models.DateTimeField(auto_now_add=True)
    ngay_xu_ly = models.DateTimeField(null=True, blank=True)
    tien_hoan = models.PositiveBigIntegerField(default=0)
    diem_tru = models.PositiveIntegerField(default=0)
    da_nhan_sach = models.BooleanField(default=False)
    da_hoan_tien = models.BooleanField(default=False)
    ma_doi_chieu = models.CharField(max_length=255, unique=True, null=True, blank=True)

    class Meta:
        db_table = 'yeu_cau_huy_hoan_tra'
        ordering = ('-ngay_tao',)


class ChiTietHoanTra(models.Model):
    yeu_cau = models.ForeignKey(YeuCauHuyHoanTra, on_delete=models.PROTECT, related_name='chi_tiet')
    chi_tiet_hoa_don = models.ForeignKey(ChiTietHoaDon, on_delete=models.PROTECT, related_name='chi_tiet_hoan_tra')
    so_luong = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    tien_hoan = models.PositiveBigIntegerField(default=0)
    so_luong_thuc_nhan = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        db_table = 'chi_tiet_hoan_tra'
        constraints = [models.UniqueConstraint(fields=['yeu_cau', 'chi_tiet_hoa_don'], name='unique_dong_hoan_tra'), models.CheckConstraint(condition=models.Q(so_luong__gt=0), name='check_hoan_tra_so_luong')]
