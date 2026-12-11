from django.conf import settings
from django.db import models


class Employee(models.Model):
    WORKING = "working"
    STOPPED = "stopped"
    STATUS_CHOICES = [(WORKING, "Đang làm việc"), (STOPPED, "Đã ngừng hoạt động")]

    code = models.CharField("Mã NV", max_length=20, unique=True, blank=True)  # tự sinh: NV0001
    full_name = models.CharField("Họ tên", max_length=150)
    phone = models.CharField("SĐT", max_length=15, unique=True)
    citizen_id = models.CharField("CCCD", max_length=12, unique=True, null=True, blank=True)
    email = models.EmailField("Email", blank=True)
    address = models.CharField("Địa chỉ", max_length=255, blank=True)
    hire_date = models.DateField("Ngày vào làm")
    status = models.CharField("Trạng thái", max_length=10, choices=STATUS_CHOICES, default=WORKING)
    stop_reason = models.CharField("Lý do ngừng", max_length=255, blank=True)
    stop_date = models.DateField("Ngày nghỉ", null=True, blank=True)
    # Liên kết 1-1 với tài khoản (có thể chưa có tài khoản)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="employee",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["code"]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.code:  # có id rồi mới sinh mã được
            self.code = f"NV{self.pk:04d}"
            super().save(update_fields=["code"])

    def __str__(self):
        return f"{self.code} – {self.full_name}"


class Attendance(models.Model):
    """Mỗi nhân viên có tối đa 1 dòng chấm công cho mỗi ngày."""
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="attendances")
    work_date = models.DateField("Ngày")
    check_in = models.TimeField("Giờ vào", null=True, blank=True)
    check_out = models.TimeField("Giờ ra", null=True, blank=True)

    class Meta:
        ordering = ["-work_date", "employee__code"]
        constraints = [
            models.UniqueConstraint(fields=["employee", "work_date"], name="uniq_attendance_employee_date"),
        ]


class AttendanceHistory(models.Model):
    """Lưu vết mỗi lần Admin bổ sung/điều chỉnh: giá trị trước/sau, người sửa, thời gian, lý do."""
    attendance = models.ForeignKey(Attendance, on_delete=models.CASCADE, related_name="history")
    old_check_in = models.TimeField(null=True, blank=True)
    old_check_out = models.TimeField(null=True, blank=True)
    new_check_in = models.TimeField(null=True, blank=True)
    new_check_out = models.TimeField(null=True, blank=True)
    edited_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    edited_at = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=255)

    class Meta:
        ordering = ["-edited_at", "-id"]
