from django.conf import settings
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models


class StoreConfig(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    name = models.CharField("Tên cửa hàng", max_length=255)
    address = models.CharField("Địa chỉ", max_length=255)
    phone = models.CharField(
        "Số điện thoại", max_length=11,
        validators=[RegexValidator(r"\A[0-9]{10,11}\Z", "Nhập 10–11 chữ số.")],
    )
    amount_per_point = models.PositiveIntegerField(
        "Số tiền để tích 1 điểm (VNĐ)", validators=[MinValueValidator(1)],
        null=True,
    )
    attendance_start = models.TimeField("Giờ bắt đầu", null=True)
    attendance_end = models.TimeField("Giờ kết thúc", null=True)
    invoice_note = models.TextField("Nội dung bổ sung trên hóa đơn", blank=True)
    revision = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        db_table = "cau_hinh_cua_hang"
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="store_config_singleton"),
            models.CheckConstraint(
                condition=models.Q(amount_per_point__gt=0),
                name="store_config_positive_points",
            ),
            models.CheckConstraint(
                condition=models.Q(attendance_start__lt=models.F("attendance_end")),
                name="store_config_attendance_order",
            ),
        ]

    def sales_snapshot(self):
        """Capture once at cart creation and copy the print data to its invoice."""
        if not self.revision:
            raise ValueError("Cửa hàng chưa được cấu hình.")
        return {
            "amount_per_point": self.amount_per_point,
            "invoice_print": {
                "name": self.name,
                "address": self.address,
                "phone": self.phone,
                "note": self.invoice_note,
            },
        }


class StoreConfigChange(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    changed_at = models.DateTimeField(auto_now_add=True)
    changes = models.JSONField()

    class Meta:
        db_table = "lich_su_cau_hinh_cua_hang"
        ordering = ("-changed_at", "-pk")
