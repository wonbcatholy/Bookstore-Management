"""Khởi tạo dữ liệu mẫu nhân viên (CN04) và chấm công (CN05) an toàn khi chạy lại.

Yêu cầu chạy trước: ``seed_demo_users`` (tạo ``admin_demo``, ``sales_demo``,
``inventory_demo``). Sử dụng các hàm nghiệp vụ trong ``apps.staff.services``
với actor ``admin_demo`` để tạo audit log và kiểm tra hợp lệ đúng quy trình.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.staff import services
from apps.staff.models import Attendance, Employee

REQUIRED_USERNAMES: tuple[str, ...] = ("admin_demo", "sales_demo", "inventory_demo")
ATTENDANCE_EMPLOYEE_KEYS: tuple[str, ...] = ("sales", "inventory", "working_1", "working_2")

CHECK_IN_OFFSETS: tuple[int, ...] = (-3, 2, 5, -1, 7, 4, 0, 8, -2, 3)
CHECK_OUT_OFFSETS: tuple[int, ...] = (5, 12, -2, 8, 15, 3, 10, -1, 6, 14)


@dataclass(frozen=True)
class EmployeeSpec:
    key: str
    full_name: str
    phone: str
    citizen_id: str
    email: str
    address: str
    hire_days_ago: int
    username: str | None = None
    status: str = Employee.WORKING
    stop_reason: str = ""
    stop_days_ago: int | None = None


@dataclass(frozen=True)
class AdjustmentSpec:
    initial_check_in: time | None
    initial_check_out: time | None
    new_check_in: time
    new_check_out: time
    reason: str


DEMO_EMPLOYEES: tuple[EmployeeSpec, ...] = (
    EmployeeSpec(
        key="admin",
        full_name="Nguyễn Minh Quân",
        phone="0900000101",
        citizen_id="079090000101",
        email="quan.admin.demo@nhasach.example.vn",
        address="101 Đường Mẫu, P. Linh Trung, TP. Thủ Đức, TP.HCM",
        hire_days_ago=650,
        username="admin_demo",
    ),
    EmployeeSpec(
        key="sales",
        full_name="Trần Thảo Vy",
        phone="0900000102",
        citizen_id="079092000102",
        email="vy.sales.demo@nhasach.example.vn",
        address="102 Đường Mẫu, P. Bến Nghé, Quận 1, TP.HCM",
        hire_days_ago=480,
        username="sales_demo",
    ),
    EmployeeSpec(
        key="inventory",
        full_name="Lê Quốc Huy",
        phone="0900000103",
        citizen_id="079094000103",
        email="huy.inventory.demo@nhasach.example.vn",
        address="103 Đường Mẫu, P. 15, Quận 11, TP.HCM",
        hire_days_ago=320,
        username="inventory_demo",
    ),
    EmployeeSpec(
        key="working_1",
        full_name="Phạm Ngọc Hân",
        phone="0900000104",
        citizen_id="",
        email="han.pham.demo@nhasach.example.vn",
        address="104 Đường Mẫu, P. Đa Kao, Quận 1, TP.HCM",
        hire_days_ago=190,
    ),
    EmployeeSpec(
        key="working_2",
        full_name="Hoàng Gia Bảo",
        phone="0900000105",
        citizen_id="",
        email="",
        address="",
        hire_days_ago=45,
    ),
    EmployeeSpec(
        key="stopped_1",
        full_name="Đỗ Thanh Tùng",
        phone="0900000106",
        citizen_id="079089000106",
        email="tung.do.demo@nhasach.example.vn",
        address="106 Đường Mẫu, P. 7, Quận 3, TP.HCM",
        hire_days_ago=540,
        status=Employee.STOPPED,
        stop_reason="Chuyển nơi công tác theo kế hoạch cá nhân (dữ liệu mẫu)",
        stop_days_ago=25,
    ),
)

ABSENT_SLOT: tuple[str, int] = ("sales", 6)
FORGOT_CHECKOUT_SLOT: tuple[str, int] = ("sales", 9)

ADJUSTMENT_SPECS: dict[tuple[str, int], AdjustmentSpec] = {
    ("sales", 3): AdjustmentSpec(
        initial_check_in=time(8, 4, 15),
        initial_check_out=None,
        new_check_in=time(8, 4, 15),
        new_check_out=time(17, 5, 0),
        reason="Bổ sung giờ ra ca do nhân viên quên chấm công lúc tan ca.",
    ),
    ("inventory", 4): AdjustmentSpec(
        initial_check_in=time(8, 1, 10),
        initial_check_out=time(17, 2, 20),
        new_check_in=time(8, 1, 10),
        new_check_out=time(17, 35, 0),
        reason="Điều chỉnh giờ ra ca do ở lại sắp xếp lô hàng nhập kho.",
    ),
    ("working_1", 2): AdjustmentSpec(
        initial_check_in=None,
        initial_check_out=None,
        new_check_in=time(8, 0, 0),
        new_check_out=time(17, 0, 0),
        reason="Bổ sung chấm công ngày nhân viên hỗ trợ kiểm kê ngoài quầy.",
    ),
}


def _normal_times(emp_idx: int, day_idx: int, work_date: date) -> tuple[time, time]:
    in_offset = CHECK_IN_OFFSETS[(day_idx + emp_idx) % len(CHECK_IN_OFFSETS)]
    out_offset = CHECK_OUT_OFFSETS[(day_idx + emp_idx) % len(CHECK_OUT_OFFSETS)]
    in_sec = (emp_idx * 17 + day_idx * 11) % 60
    out_sec = (emp_idx * 23 + day_idx * 13) % 60
    check_in_dt = datetime.combine(work_date, time(8, 0)) + timedelta(
        minutes=in_offset, seconds=in_sec
    )
    check_out_dt = datetime.combine(work_date, time(17, 0)) + timedelta(
        minutes=out_offset, seconds=out_sec
    )
    return check_in_dt.time(), check_out_dt.time()


def _find_existing_matches(
    spec: EmployeeSpec, linked_user
) -> tuple[Employee | None, Employee | None]:
    query = Q(phone=spec.phone)
    if spec.citizen_id:
        query |= Q(citizen_id=spec.citizen_id)
    existing_by_key = Employee.objects.filter(query).first()
    existing_by_user = (
        Employee.objects.filter(user=linked_user).first()
        if linked_user is not None
        else None
    )
    return existing_by_key, existing_by_user


def _matches_unlinked_demo_spec(emp: Employee, spec: EmployeeSpec) -> bool:
    return (
        emp.user_id is None
        and emp.full_name == spec.full_name
        and emp.phone == spec.phone
        and (emp.citizen_id or "") == spec.citizen_id
        and emp.email == spec.email
        and emp.address == spec.address
    )


def _seed_employees(
    users_by_name: dict[str, object],
    admin_demo,
    today: date,
) -> tuple[dict[str, tuple[Employee, bool]], int, int]:
    """Return attendance-eligible demo employees keyed by ``spec.key``.

    Existing employees matched only by phone/CCCD (not linked to the demo
    account and not created by this seed) are never modified and excluded from
    seeded attendance.
    """
    attendance_targets: dict[str, tuple[Employee, bool]] = {}
    created_count = 0
    skipped_count = 0

    for spec in DEMO_EMPLOYEES:
        linked_user = users_by_name[spec.username] if spec.username else None
        existing_by_key, existing_by_user = _find_existing_matches(spec, linked_user)

        if existing_by_key is not None or existing_by_user is not None:
            skipped_count += 1
            if spec.key in ATTENDANCE_EMPLOYEE_KEYS:
                if existing_by_user is not None:
                    # Exact demo employee linked to this demo account.
                    attendance_targets[spec.key] = (existing_by_user, False)
                elif (
                    linked_user is None
                    and existing_by_key is not None
                    and _matches_unlinked_demo_spec(existing_by_key, spec)
                    and Attendance.objects.filter(employee=existing_by_key).exists()
                ):
                    # Previously seeded unlinked demo employee (used for skipped counts).
                    attendance_targets[spec.key] = (existing_by_key, True)
            continue

        emp = services.create_employee(
            admin_demo,
            {
                "full_name": spec.full_name,
                "phone": spec.phone,
                "citizen_id": spec.citizen_id,
                "email": spec.email,
                "address": spec.address,
                "hire_date": today - timedelta(days=spec.hire_days_ago),
            },
        )
        if linked_user is not None:
            emp.user = linked_user
            emp.save(update_fields=["user"])

        if spec.status == Employee.STOPPED and spec.stop_days_ago is not None:
            emp = services.stop_employee(
                admin_demo,
                emp,
                spec.stop_reason,
                today - timedelta(days=spec.stop_days_ago),
            )

        if spec.key in ATTENDANCE_EMPLOYEE_KEYS:
            attendance_targets[spec.key] = (emp, False)
        created_count += 1

    return attendance_targets, created_count, skipped_count


def _planned_attendance_count(emp_key: str) -> int:
    return sum(1 for day_idx in range(10) if (emp_key, day_idx) != ABSENT_SLOT)


def _planned_adjustment_count(emp_key: str) -> int:
    return sum(1 for day_idx in range(10) if (emp_key, day_idx) in ADJUSTMENT_SPECS)


def _seed_attendance(
    attendance_targets: dict[str, tuple[Employee, bool]],
    admin_demo,
    today: date,
) -> tuple[int, int, int, int]:
    past_dates = [today - timedelta(days=offset) for offset in range(14, 0, -1)]
    weekdays = [d for d in past_dates if d.weekday() < 5]

    att_created = 0
    att_skipped = 0
    adj_created = 0
    adj_skipped = 0

    for emp_idx, emp_key in enumerate(ATTENDANCE_EMPLOYEE_KEYS):
        target = attendance_targets.get(emp_key)
        if target is None:
            continue
        emp, skip_only = target
        if emp.status != Employee.WORKING:
            continue

        # Once a demo employee has any attendance record, never create, fill,
        # or adjust attendance for that employee again, on any date.
        if Attendance.objects.filter(employee=emp).exists():
            att_skipped += _planned_attendance_count(emp_key)
            adj_skipped += _planned_adjustment_count(emp_key)
            continue

        if skip_only:
            continue

        for day_idx, work_date in enumerate(weekdays):
            if work_date >= today or work_date < emp.hire_date:
                continue
            if emp.stop_date and work_date > emp.stop_date:
                continue

            slot = (emp_key, day_idx)
            if slot == ABSENT_SLOT:
                continue

            if slot == FORGOT_CHECKOUT_SLOT:
                Attendance.objects.create(
                    employee=emp,
                    work_date=work_date,
                    check_in=time(8, 2, 18),
                    check_out=None,
                )
                att_created += 1
                continue

            if slot in ADJUSTMENT_SPECS:
                adj = ADJUSTMENT_SPECS[slot]
                if adj.initial_check_in is not None:
                    Attendance.objects.create(
                        employee=emp,
                        work_date=work_date,
                        check_in=adj.initial_check_in,
                        check_out=adj.initial_check_out,
                    )
                services.adjust_attendance(
                    admin_demo,
                    emp,
                    work_date,
                    adj.new_check_in,
                    adj.new_check_out,
                    adj.reason,
                )
                att_created += 1
                adj_created += 1
                continue

            in_t, out_t = _normal_times(emp_idx, day_idx, work_date)
            Attendance.objects.create(
                employee=emp,
                work_date=work_date,
                check_in=in_t,
                check_out=out_t,
            )
            att_created += 1

    return att_created, att_skipped, adj_created, adj_skipped


class Command(BaseCommand):
    help = (
        "Khởi tạo dữ liệu mẫu cho phân hệ nhân viên (CN04) và chấm công (CN05). "
        "Yêu cầu đã chạy seed_demo_users."
    )

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()
        users_by_name = {
            user.username: user
            for user in User.objects.filter(username__in=REQUIRED_USERNAMES)
        }
        missing_users = [name for name in REQUIRED_USERNAMES if name not in users_by_name]
        if missing_users:
            missing_str = ", ".join(missing_users)
            raise CommandError(
                f"Thiếu tài khoản demo ({missing_str}). "
                "Vui lòng chạy 'python manage.py seed_demo_users' trước."
            )

        admin_demo = users_by_name["admin_demo"]
        today = timezone.localdate()

        attendance_targets, emp_created, emp_skipped = _seed_employees(
            users_by_name, admin_demo, today
        )
        att_created, att_skipped, adj_created, adj_skipped = _seed_attendance(
            attendance_targets, admin_demo, today
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"Hoàn tất tạo dữ liệu mẫu nhân sự & chấm công: "
                f"nhân viên (tạo mới {emp_created}, bỏ qua {emp_skipped}), "
                f"chấm công (tạo mới {att_created}, bỏ qua {att_skipped}), "
                f"điều chỉnh (tạo mới {adj_created}, bỏ qua {adj_skipped})."
            )
        )
