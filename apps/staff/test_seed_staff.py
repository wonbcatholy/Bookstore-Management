"""Kiểm thử management command ``seed_staff`` (CN04 & CN05)."""

from datetime import time, timedelta
from io import StringIO
import re
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.common.models import AuditLog
from apps.staff import services
from apps.staff.management.commands.seed_staff import DEMO_EMPLOYEES
from apps.staff.models import Attendance, AttendanceHistory, Employee

User = get_user_model()


class SeedStaffCommandTests(TestCase):
    def _seed_demo_users(self) -> dict[str, object]:
        with override_settings(DEBUG=True):
            call_command("seed_demo_users", stdout=StringIO())
        return {
            user.username: user
            for user in User.objects.filter(
                username__in=("admin_demo", "sales_demo", "inventory_demo")
            )
        }

    def test_missing_prerequisites_raises_command_error_without_writes(self):
        # 1. No demo users at all
        with self.assertRaises(CommandError) as ctx_empty:
            call_command("seed_staff", stdout=StringIO())
        self.assertIn("seed_demo_users", str(ctx_empty.exception))
        self.assertEqual(Employee.objects.count(), 0)
        self.assertEqual(Attendance.objects.count(), 0)
        self.assertEqual(AttendanceHistory.objects.count(), 0)
        self.assertEqual(AuditLog.objects.count(), 0)

        # 2. Partial demo users (missing inventory_demo)
        User.objects.create_user(username="admin_demo", password="Demo@12345")
        User.objects.create_user(username="sales_demo", password="Demo@12345")
        with self.assertRaises(CommandError) as ctx_partial:
            call_command("seed_staff", stdout=StringIO())
        self.assertIn("inventory_demo", str(ctx_partial.exception))
        self.assertIn("seed_demo_users", str(ctx_partial.exception))
        self.assertEqual(Employee.objects.count(), 0)
        self.assertEqual(Attendance.objects.count(), 0)

        # 3. Missing admin_demo (actor)
        User.objects.filter(username="admin_demo").delete()
        User.objects.create_user(username="inventory_demo", password="Demo@12345")
        with self.assertRaises(CommandError) as ctx_no_admin:
            call_command("seed_staff", stdout=StringIO())
        self.assertIn("admin_demo", str(ctx_no_admin.exception))
        self.assertIn("seed_demo_users", str(ctx_no_admin.exception))
        self.assertEqual(Employee.objects.count(), 0)

    def test_first_run_creates_employees_attendance_and_adjustment_history(self):
        users = self._seed_demo_users()
        today = timezone.localdate()
        out = StringIO()

        call_command("seed_staff", stdout=out)
        output = out.getvalue()
        self.assertIn("nhân viên (tạo mới 6, bỏ qua 0)", output)
        self.assertIn("chấm công (tạo mới 39, bỏ qua 0)", output)
        self.assertIn("điều chỉnh (tạo mới 3, bỏ qua 0)", output)

        # 6 employees created with proper statuses and links
        self.assertEqual(Employee.objects.count(), 6)
        working = list(Employee.objects.filter(status=Employee.WORKING))
        stopped = list(Employee.objects.filter(status=Employee.STOPPED))
        self.assertEqual(len(working), 5)
        self.assertEqual(len(stopped), 1)

        for username in ("admin_demo", "sales_demo", "inventory_demo"):
            emp = Employee.objects.get(user=users[username])
            self.assertEqual(emp.status, Employee.WORKING)

        unlinked = list(Employee.objects.filter(user__isnull=True))
        self.assertEqual(len(unlinked), 3)
        self.assertEqual(sum(1 for e in unlinked if e.status == Employee.WORKING), 2)
        self.assertEqual(sum(1 for e in unlinked if e.status == Employee.STOPPED), 1)

        stopped_emp = stopped[0]
        self.assertTrue(stopped_emp.stop_reason.strip())
        self.assertIsNotNone(stopped_emp.stop_date)
        self.assertGreaterEqual(stopped_emp.stop_date, stopped_emp.hire_date)

        # Validations: fake 10-digit unique phones, some 12-digit citizen_ids, hire_dates within last 2 years
        two_years_ago = today - timedelta(days=730)
        phones = set()
        cccds = []
        for emp in Employee.objects.all():
            self.assertRegex(emp.phone, r"^0\d{9}$")
            phones.add(emp.phone)
            if emp.citizen_id:
                self.assertRegex(emp.citizen_id, r"^\d{12}$")
                cccds.append(emp.citizen_id)
            self.assertGreaterEqual(emp.hire_date, two_years_ago)
            self.assertLessEqual(emp.hire_date, today)
        self.assertEqual(len(phones), 6)
        self.assertGreaterEqual(len(cccds), 3)
        self.assertLess(len(cccds), 6)

        # Audit logs created with actor admin_demo
        admin_demo = users["admin_demo"]
        self.assertEqual(
            AuditLog.objects.filter(actor=admin_demo, action="employee.create").count(),
            6,
        )
        self.assertEqual(
            AuditLog.objects.filter(actor=admin_demo, action="employee.stop").count(),
            1,
        )

        # Attendance rules: last 14 days, no weekends, no today, no stopped employee after stop date
        self.assertEqual(Attendance.objects.count(), 39)
        self.assertFalse(
            Attendance.objects.filter(work_date__gte=today).exists()
        )
        self.assertFalse(
            Attendance.objects.filter(work_date__lt=today - timedelta(days=14)).exists()
        )
        for att in Attendance.objects.all():
            self.assertLess(att.work_date.weekday(), 5)
            self.assertNotEqual(att.employee_id, stopped_emp.pk)
            self.assertNotEqual(att.employee.user_id, admin_demo.pk)
            if att.check_in:
                self.assertGreaterEqual(att.check_in, time(7, 50))
                self.assertLessEqual(att.check_in, time(8, 15))
            if att.check_in and att.check_out:
                self.assertGreaterEqual(att.check_out, time(16, 50))
                self.assertLessEqual(att.check_out, time(17, 45))
                self.assertLess(att.check_in, att.check_out)

        self.assertEqual(
            Attendance.objects.filter(
                employee=stopped_emp, work_date__gt=stopped_emp.stop_date
            ).count(),
            0,
        )

        # Deliberate screen-exercise cases
        sales_emp = Employee.objects.get(user=users["sales_demo"])
        inv_emp = Employee.objects.get(user=users["inventory_demo"])
        self.assertEqual(Attendance.objects.filter(employee=sales_emp).count(), 9)  # 1 weekday absent
        self.assertEqual(Attendance.objects.filter(employee=inv_emp).count(), 10)

        forgot_records = Attendance.objects.filter(
            check_in__isnull=False, check_out__isnull=True
        )
        self.assertEqual(forgot_records.count(), 1)
        self.assertEqual(forgot_records.first().employee_id, sales_emp.pk)

        # Adjustment history (2-3 records adjusted via admin service with Vietnamese reasons)
        histories = list(AttendanceHistory.objects.select_related("edited_by"))
        self.assertEqual(len(histories), 3)
        for hist in histories:
            self.assertEqual(hist.edited_by_id, admin_demo.pk)
            self.assertTrue(hist.reason.strip())
            self.assertTrue(
                re.search(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", hist.reason.lower())
            )
        self.assertEqual(
            AuditLog.objects.filter(actor=admin_demo, action="attendance.adjust").count(),
            3,
        )

        # Today has no attendance for demo staff accounts so check-in works
        self.assertFalse(
            Attendance.objects.filter(
                employee__in=[sales_emp, inv_emp], work_date=today
            ).exists()
        )
        services.check_in(users["sales_demo"])
        services.check_in(users["inventory_demo"])
        self.assertEqual(
            Attendance.objects.filter(
                employee__in=[sales_emp, inv_emp], work_date=today
            ).count(),
            2,
        )

    def test_second_run_is_idempotent_and_preserves_today_check_in(self):
        users = self._seed_demo_users()
        call_command("seed_staff", stdout=StringIO())

        # Demo staff logs in and checks in today
        services.check_in(users["sales_demo"])

        emp_snapshot = list(
            Employee.objects.order_by("pk").values(
                "pk", "code", "full_name", "phone", "citizen_id", "status", "user_id"
            )
        )
        att_snapshot = list(
            Attendance.objects.order_by("pk").values(
                "pk", "employee_id", "work_date", "check_in", "check_out"
            )
        )
        hist_snapshot = list(
            AttendanceHistory.objects.order_by("pk").values(
                "pk", "attendance_id", "old_check_in", "old_check_out",
                "new_check_in", "new_check_out", "edited_by_id", "reason"
            )
        )
        audit_count = AuditLog.objects.count()

        out_second = StringIO()
        call_command("seed_staff", stdout=out_second)
        second_output = out_second.getvalue()

        self.assertIn("nhân viên (tạo mới 0, bỏ qua 6)", second_output)
        self.assertIn("chấm công (tạo mới 0, bỏ qua 39)", second_output)
        self.assertIn("điều chỉnh (tạo mới 0, bỏ qua 3)", second_output)

        self.assertEqual(
            list(
                Employee.objects.order_by("pk").values(
                    "pk", "code", "full_name", "phone", "citizen_id", "status", "user_id"
                )
            ),
            emp_snapshot,
        )
        self.assertEqual(
            list(
                Attendance.objects.order_by("pk").values(
                    "pk", "employee_id", "work_date", "check_in", "check_out"
                )
            ),
            att_snapshot,
        )
        self.assertEqual(
            list(
                AttendanceHistory.objects.order_by("pk").values(
                    "pk", "attendance_id", "old_check_in", "old_check_out",
                    "new_check_in", "new_check_out", "edited_by_id", "reason"
                )
            ),
            hist_snapshot,
        )
        self.assertEqual(AuditLog.objects.count(), audit_count)

    def test_does_not_overwrite_preexisting_employees_on_key_or_user_collision(self):
        users = self._seed_demo_users()
        today = timezone.localdate()

        sales_spec = next(s for s in DEMO_EMPLOYEES if s.key == "sales")
        inv_spec = next(s for s in DEMO_EMPLOYEES if s.key == "inventory")

        # Pre-existing employee matching phone
        existing_by_phone = services.create_employee(
            users["admin_demo"],
            {
                "full_name": "Nhân viên sẵn có theo SĐT",
                "phone": sales_spec.phone,
                "hire_date": today - timedelta(days=100),
            },
        )
        # Pre-existing employee matching citizen_id (with different phone)
        existing_by_cccd = services.create_employee(
            users["admin_demo"],
            {
                "full_name": "Nhân viên sẵn có theo CCCD",
                "phone": "0988777666",
                "citizen_id": inv_spec.citizen_id,
                "hire_date": today - timedelta(days=90),
            },
        )
        # Pre-existing employee already linked to admin_demo (with different phone/CCCD)
        existing_by_user = services.create_employee(
            users["admin_demo"],
            {
                "full_name": "Quản trị viên sẵn có",
                "phone": "0977666555",
                "hire_date": today - timedelta(days=200),
            },
        )
        existing_by_user.user = users["admin_demo"]
        existing_by_user.save(update_fields=["user"])

        out = StringIO()
        call_command("seed_staff", stdout=out)

        self.assertIn("nhân viên (tạo mới 3, bỏ qua 3)", out.getvalue())
        self.assertEqual(Employee.objects.count(), 6)

        existing_by_phone.refresh_from_db()
        existing_by_cccd.refresh_from_db()
        existing_by_user.refresh_from_db()

        self.assertEqual(existing_by_phone.full_name, "Nhân viên sẵn có theo SĐT")
        self.assertIsNone(existing_by_phone.user)
        self.assertEqual(existing_by_cccd.full_name, "Nhân viên sẵn có theo CCCD")
        self.assertEqual(existing_by_cccd.phone, "0988777666")
        self.assertEqual(existing_by_user.full_name, "Quản trị viên sẵn có")
        self.assertEqual(existing_by_user.phone, "0977666555")

        # Colliding employees matched only by phone/citizen_id receive NO seeded attendance or history
        self.assertEqual(Attendance.objects.filter(employee=existing_by_phone).count(), 0)
        self.assertEqual(
            AttendanceHistory.objects.filter(attendance__employee=existing_by_phone).count(),
            0,
        )
        self.assertEqual(Attendance.objects.filter(employee=existing_by_cccd).count(), 0)
        self.assertEqual(
            AttendanceHistory.objects.filter(attendance__employee=existing_by_cccd).count(),
            0,
        )
        self.assertFalse(Employee.objects.filter(user=users["sales_demo"]).exists())
        self.assertFalse(Employee.objects.filter(user=users["inventory_demo"]).exists())

    def test_colliding_unlinked_employee_for_unlinked_spec_receives_no_attendance(self):
        users = self._seed_demo_users()
        today = timezone.localdate()
        working_1_spec = next(s for s in DEMO_EMPLOYEES if s.key == "working_1")

        # Even if an unlinked employee pre-exists with working_1's exact phone (or attributes),
        # it was not created by this seed and must not receive attendance or adjustment history.
        colliding_unlinked = services.create_employee(
            users["admin_demo"],
            {
                "full_name": "Nhân viên ngoài seed",
                "phone": working_1_spec.phone,
                "hire_date": today - timedelta(days=60),
            },
        )
        other_user = User.objects.create_user(username="other_real_user", password="Demo@12345")
        sales_spec = next(s for s in DEMO_EMPLOYEES if s.key == "sales")
        colliding_other_user = services.create_employee(
            users["admin_demo"],
            {
                "full_name": "Nhân viên tài khoản khác",
                "phone": sales_spec.phone,
                "hire_date": today - timedelta(days=60),
            },
        )
        colliding_other_user.user = other_user
        colliding_other_user.save(update_fields=["user"])

        call_command("seed_staff", stdout=StringIO())

        colliding_unlinked.refresh_from_db()
        colliding_other_user.refresh_from_db()
        self.assertEqual(colliding_unlinked.full_name, "Nhân viên ngoài seed")
        self.assertEqual(colliding_other_user.user_id, other_user.pk)
        self.assertEqual(Attendance.objects.filter(employee=colliding_unlinked).count(), 0)
        self.assertEqual(
            AttendanceHistory.objects.filter(attendance__employee=colliding_unlinked).count(),
            0,
        )
        self.assertEqual(Attendance.objects.filter(employee=colliding_other_user).count(), 0)
        self.assertEqual(
            AttendanceHistory.objects.filter(attendance__employee=colliding_other_user).count(),
            0,
        )

    def test_existing_employee_for_same_linked_user_gets_seeded_only_if_no_attendance_yet(self):
        users = self._seed_demo_users()
        today = timezone.localdate()

        sales_emp = services.create_employee(
            users["admin_demo"],
            {
                "full_name": "NV Bán Hàng Có Sẵn",
                "phone": "0988111222",
                "hire_date": today - timedelta(days=90),
            },
        )
        sales_emp.user = users["sales_demo"]
        sales_emp.save(update_fields=["user"])

        inv_emp = services.create_employee(
            users["admin_demo"],
            {
                "full_name": "NV Kho Đã Chấm Công",
                "phone": "0988111333",
                "hire_date": today - timedelta(days=90),
            },
        )
        inv_emp.user = users["inventory_demo"]
        inv_emp.save(update_fields=["user"])
        services.check_in(users["inventory_demo"])

        call_command("seed_staff", stdout=StringIO())

        sales_emp.refresh_from_db()
        inv_emp.refresh_from_db()
        self.assertEqual(sales_emp.full_name, "NV Bán Hàng Có Sẵn")
        self.assertEqual(sales_emp.phone, "0988111222")
        # Linked demo account without prior attendance gets its 9 seeded attendance rows & 1 adjustment
        self.assertEqual(Attendance.objects.filter(employee=sales_emp).count(), 9)
        self.assertEqual(
            AttendanceHistory.objects.filter(attendance__employee=sales_emp).count(),
            1,
        )
        # Linked demo account that already had an attendance record is untouched
        self.assertEqual(Attendance.objects.filter(employee=inv_emp).count(), 1)
        self.assertEqual(
            AttendanceHistory.objects.filter(attendance__employee=inv_emp).count(),
            0,
        )

    def test_rerun_on_mocked_later_date_creates_nothing_and_preserves_absence(self):
        users = self._seed_demo_users()
        base_today = timezone.localdate()

        call_command("seed_staff", stdout=StringIO())

        sales_emp = Employee.objects.get(user=users["sales_demo"])
        self.assertEqual(Attendance.objects.filter(employee=sales_emp).count(), 9)

        emp_snapshot = list(
            Employee.objects.order_by("pk").values(
                "pk", "code", "full_name", "phone", "citizen_id", "status", "user_id"
            )
        )
        att_snapshot = list(
            Attendance.objects.order_by("pk").values(
                "pk", "employee_id", "work_date", "check_in", "check_out"
            )
        )
        hist_snapshot = list(
            AttendanceHistory.objects.order_by("pk").values(
                "pk", "attendance_id", "old_check_in", "old_check_out",
                "new_check_in", "new_check_out", "edited_by_id", "reason"
            )
        )
        audit_count = AuditLog.objects.count()

        for days_later in (1, 5, 14, 30):
            later_date = base_today + timedelta(days=days_later)
            with self.subTest(days_later=days_later):
                out = StringIO()
                with mock.patch(
                    "apps.staff.management.commands.seed_staff.timezone.localdate",
                    return_value=later_date,
                ):
                    call_command("seed_staff", stdout=out)

                output = out.getvalue()
                self.assertIn("nhân viên (tạo mới 0, bỏ qua 6)", output)
                self.assertIn("chấm công (tạo mới 0, bỏ qua 39)", output)
                self.assertIn("điều chỉnh (tạo mới 0, bỏ qua 3)", output)
                self.assertEqual(
                    list(
                        Employee.objects.order_by("pk").values(
                            "pk", "code", "full_name", "phone", "citizen_id", "status", "user_id"
                        )
                    ),
                    emp_snapshot,
                )
                self.assertEqual(
                    list(
                        Attendance.objects.order_by("pk").values(
                            "pk", "employee_id", "work_date", "check_in", "check_out"
                        )
                    ),
                    att_snapshot,
                )
                self.assertEqual(
                    list(
                        AttendanceHistory.objects.order_by("pk").values(
                            "pk", "attendance_id", "old_check_in", "old_check_out",
                            "new_check_in", "new_check_out", "edited_by_id", "reason"
                        )
                    ),
                    hist_snapshot,
                )
                self.assertEqual(AuditLog.objects.count(), audit_count)

    def test_seeded_data_works_with_cn04_and_cn05_screens(self):
        from django.urls import reverse

        users = self._seed_demo_users()
        call_command("seed_staff", stdout=StringIO())

        today = timezone.localdate()
        date_from = (today - timedelta(days=14)).isoformat()
        date_to = today.isoformat()

        # Admin views CN04 and CN05 manage/adjust
        self.client.force_login(users["admin_demo"])
        emp_list_res = self.client.get(reverse("staff:employee_list"))
        self.assertEqual(emp_list_res.status_code, 200)
        self.assertContains(emp_list_res, "Đang làm việc")
        self.assertContains(emp_list_res, "Đã ngừng hoạt động")

        stopped_emp = Employee.objects.get(status=Employee.STOPPED)
        detail_res = self.client.get(
            reverse("staff:employee_detail", kwargs={"pk": stopped_emp.pk})
        )
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, stopped_emp.stop_reason)

        manage_res = self.client.get(
            reverse("staff:attendance_manage"),
            {"date_from": date_from, "date_to": date_to},
        )
        self.assertEqual(manage_res.status_code, 200)
        self.assertContains(manage_res, "Đủ ca")
        self.assertContains(manage_res, "Chưa ra ca")

        adjust_res = self.client.get(reverse("staff:attendance_adjust"))
        self.assertEqual(adjust_res.status_code, 200)
        self.assertContains(adjust_res, "Bổ sung giờ ra ca")

        # Sales & inventory staff can view personal attendance and check in today
        for username in ("sales_demo", "inventory_demo"):
            self.client.force_login(users[username])
            me_res = self.client.get(
                reverse("staff:attendance_me"),
                {"date_from": date_from, "date_to": date_to},
            )
            self.assertEqual(me_res.status_code, 200)
            self.assertContains(me_res, "Chưa vào ca")
            self.assertContains(me_res, "Vào ca")

            check_in_res = self.client.post(reverse("staff:check_in"))
            self.assertRedirects(check_in_res, reverse("staff:attendance_me"))
            me_after = self.client.get(reverse("staff:attendance_me"))
            self.assertContains(me_after, "Đang trong ca")

