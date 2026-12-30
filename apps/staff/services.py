"""Nghiệp vụ CN04 (hồ sơ nhân viên) và CN05 (chấm công). View chỉ gọi hàm ở đây."""
import re
from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from apps.common import audit
from apps.common.exceptions import BusinessError

from .models import Attendance, AttendanceHistory, Employee

PHONE_RE = re.compile(r"^0\d{9}$")        # SĐT Việt Nam 10 số
CCCD_RE = re.compile(r"^[0-9]{12}$")  # CCCD 12 số

_EMPLOYEE_AUDIT_FIELD_LABELS: dict[str, str] = {
    "full_name": "Họ tên",
    "phone": "Số điện thoại",
    "citizen_id": "CCCD",
    "email": "Email",
    "address": "Địa chỉ",
    "hire_date": "Ngày vào làm",
}


def _format_audit_value(value) -> str:
    if value is None or (isinstance(value, str) and not value):
        return "(trống)"
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    return str(value)


def _format_audit_time(value) -> str:
    if value is None:
        return "(trống)"
    return value.strftime("%H:%M:%S")


# ============================================================ CN04: HỒ SƠ NHÂN VIÊN
def validate_employee_data(data, instance=None) -> tuple[dict, dict[str, list[str]]]:
    """Validate and normalize employee payload, returning ``(cleaned, field_errors)``.

    Single source of truth for employee validation rules shared by ``EmployeeForm``
    and service write helpers (``create_employee`` / ``update_employee``).
    """
    full_name = (data.get("full_name") or "").strip()
    phone = (data.get("phone") or "").strip()
    citizen_id = (data.get("citizen_id") or "").strip() or None   # rỗng -> None (để UNIQUE không bị trùng "")
    email = (data.get("email") or "").strip()
    address = (data.get("address") or "").strip()
    hire_date = data.get("hire_date")

    errors: dict[str, list[str]] = {}

    def _add(field: str, message: str) -> None:
        errors.setdefault(field, []).append(message)

    if not full_name:
        _add("full_name", "Vui lòng nhập họ tên.")
    if not phone:
        _add("phone", "Vui lòng nhập số điện thoại.")
    if not hire_date:
        _add("hire_date", "Vui lòng nhập ngày vào làm.")

    phone_valid = False
    if phone:
        if not PHONE_RE.match(phone):
            _add("phone", "SĐT phải gồm 10 chữ số và bắt đầu bằng 0.")
        else:
            phone_valid = True

    citizen_id_valid = False
    if citizen_id:
        if not CCCD_RE.match(citizen_id):
            _add("citizen_id", "CCCD phải gồm 12 chữ số.")
        else:
            citizen_id_valid = True

    if email:
        try:
            validate_email(email)
        except ValidationError:
            _add("email", "Vui lòng nhập đúng địa chỉ email, ví dụ ten@example.com.")

    if phone_valid or citizen_id_valid:
        others = Employee.objects.exclude(pk=instance.pk) if instance else Employee.objects.all()
        if phone_valid and others.filter(phone=phone).exists():
            _add("phone", "SĐT đã thuộc về nhân viên khác.")
        if citizen_id_valid and others.filter(citizen_id=citizen_id).exists():
            _add("citizen_id", "CCCD đã thuộc về nhân viên khác.")

    cleaned = dict(
        full_name=full_name,
        phone=phone,
        citizen_id=citizen_id,
        email=email,
        address=address,
        hire_date=hire_date,
    )
    return cleaned, errors


def _clean_employee(data, instance=None):
    cleaned, errors = validate_employee_data(data, instance=instance)
    if errors:
        if not cleaned["full_name"] or not cleaned["phone"] or not cleaned["hire_date"]:
            raise BusinessError("Vui lòng nhập đủ Họ tên, SĐT và Ngày vào làm.")
        first_messages = next(iter(errors.values()))
        raise BusinessError(first_messages[0])
    return cleaned


@transaction.atomic
def create_employee(actor, data):
    clean = _clean_employee(data)
    emp = Employee.objects.create(**clean)          # status mặc định = Đang làm việc, chưa tạo TK
    audit.log(actor, "employee.create", f"employee:{emp.pk}", f"{emp.code} {emp.full_name}")
    return emp


@transaction.atomic
def update_employee(actor, emp, data):
    clean = _clean_employee(data, instance=emp)
    changes = [
        f"{_EMPLOYEE_AUDIT_FIELD_LABELS.get(k, k)}: {_format_audit_value(getattr(emp, k))} → {_format_audit_value(v)}"
        for k, v in clean.items()
        if getattr(emp, k) != v
    ]
    for k, v in clean.items():
        setattr(emp, k, v)
    emp.save()
    detail = "; ".join(changes) if changes else "Không có thay đổi"
    audit.log(actor, "employee.update", f"employee:{emp.pk}", detail)
    return emp


@transaction.atomic
def stop_employee(actor, emp, reason, stop_date):
    """Ngừng hoạt động nhân viên + tự khóa tài khoản liên kết, trong 1 transaction.
    Nếu khóa tài khoản lỗi (vd đây là Admin cuối cùng) -> rollback cả hai."""
    from apps.accounts import services as account_services   # import trễ để tránh vòng lặp import

    emp = Employee.objects.select_for_update().get(pk=emp.pk)
    reason = (reason or "").strip()
    if emp.status != Employee.WORKING:
        raise BusinessError("Nhân viên này đã ngừng hoạt động.")
    if not reason or not stop_date:
        raise BusinessError("Vui lòng nhập lý do và ngày nghỉ.")
    if stop_date < emp.hire_date:
        raise BusinessError("Ngày nghỉ không được trước ngày vào làm.")

    emp.status = Employee.STOPPED
    emp.stop_reason = reason
    emp.stop_date = stop_date
    emp.save(update_fields=["status", "stop_reason", "stop_date"])

    user = emp.user
    locked_user = None
    if user and user.is_active:
        account_services.lock_account(actor, user, f"Nhân viên ngừng hoạt động: {reason}")
        locked_user = user
    audit.log(actor, "employee.stop", f"employee:{emp.pk}", f"{reason} (nghỉ từ {stop_date:%d/%m/%Y})")
    emp._locked_user = locked_user
    return emp


# ============================================================ CN05: CHẤM CÔNG
def _employee_of(user):
    emp = Employee.objects.filter(user=user).first()
    if not emp or emp.status != Employee.WORKING:
        raise BusinessError("Tài khoản chưa liên kết với hồ sơ nhân viên đang làm việc.")
    return emp


def _now():
    now = timezone.localtime()                      # LUÔN lấy giờ server, không tin giờ máy khách
    return now.date(), now.time().replace(microsecond=0)


@transaction.atomic
def check_in(user):
    emp = _employee_of(user)
    today, now_t = _now()
    _, created = Attendance.objects.get_or_create(
        employee=emp, work_date=today, defaults={"check_in": now_t})
    if not created:
        raise BusinessError("Hôm nay bạn đã vào ca rồi.")
    return now_t


@transaction.atomic
def check_out(user):
    emp = _employee_of(user)
    today, now_t = _now()
    att = Attendance.objects.select_for_update().filter(employee=emp, work_date=today).first()
    if not att or not att.check_in:
        raise BusinessError("Hôm nay bạn chưa vào ca nên chưa thể ra ca.")
    if att.check_out:
        raise BusinessError("Hôm nay bạn đã ra ca rồi.")
    att.check_out = now_t
    att.save(update_fields=["check_out"])
    return now_t


def default_range():
    today = timezone.localdate()
    return today.replace(day=1), today              # mặc định: đầu tháng -> hôm nay


def attendance_queryset(employee=None, date_from=None, date_to=None):
    qs = Attendance.objects.select_related("employee").order_by("-work_date", "employee__code", "pk")
    if employee:
        qs = qs.filter(employee=employee)
    if date_from:
        qs = qs.filter(work_date__gte=date_from)
    if date_to:
        qs = qs.filter(work_date__lte=date_to)
    return qs


@transaction.atomic
def adjust_attendance(actor, employee, work_date, check_in_t, check_out_t, reason):
    """Admin bổ sung/điều chỉnh. Có hiệu lực ngay và luôn ghi lịch sử."""
    reason = (reason or "").strip()
    if not (employee and work_date and check_in_t and check_out_t and reason):
        raise BusinessError("Vui lòng nhập đủ nhân viên, ngày, giờ vào, giờ ra và lý do.")
    if work_date > timezone.localdate():
        raise BusinessError("Không được chấm công cho ngày trong tương lai.")
    if check_in_t >= check_out_t:
        raise BusinessError("Giờ vào phải nhỏ hơn giờ ra.")

    att = Attendance.objects.select_for_update().filter(employee=employee, work_date=work_date).first()
    old_in = old_out = None
    if att:
        old_in, old_out = att.check_in, att.check_out
        att.check_in, att.check_out = check_in_t, check_out_t
        att.save(update_fields=["check_in", "check_out"])
    else:
        att = Attendance.objects.create(
            employee=employee, work_date=work_date, check_in=check_in_t, check_out=check_out_t)

    AttendanceHistory.objects.create(
        attendance=att, old_check_in=old_in, old_check_out=old_out,
        new_check_in=check_in_t, new_check_out=check_out_t,
        edited_by=actor, reason=reason)
    old_range = f"{_format_audit_time(old_in)} – {_format_audit_time(old_out)}"
    new_range = f"{_format_audit_time(check_in_t)} – {_format_audit_time(check_out_t)}"
    audit.log(
        actor,
        "attendance.adjust",
        f"attendance:{att.pk}",
        f"{employee.code} ({work_date:%d/%m/%Y}): {old_range} → {new_range}. Lý do: {reason}",
    )
    return att
