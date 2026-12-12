from datetime import date, time
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone
from apps.accounts.roles import ADMIN, SALES
from apps.common.exceptions import BusinessError
from . import services
from .models import Attendance, AttendanceHistory, Employee

User = get_user_model()
PW = 'Str0ng-Passw0rd!'

def emp(n, **kw):
    data = {'full_name': f'NV {n}', 'phone': f'09000000{n:02d}', 'hire_date': date(2025, 1, 1)}
    data.update(kw)
    return services.create_employee(None, data)

def account(employee, username, role):
    user = User.objects.create_user(username=username, email=f'{username}@example.test', password=PW)
    user.groups.add(Group.objects.get(name=role))
    employee.user = user
    employee.save(update_fields=['user'])
    return user

class EmployeeTests(TestCase):
    def test_auto_code_and_defaults(self):
        employee = emp(1)
        self.assertEqual(employee.code, f'NV{employee.pk:04d}')
        self.assertEqual(employee.status, Employee.WORKING)
        self.assertIsNone(employee.user)

    def test_validation_and_uniqueness(self):
        emp(1, citizen_id='012345678901')
        with self.assertRaises(BusinessError): emp(2, phone='0900000001')
        with self.assertRaises(BusinessError): emp(3, citizen_id='012345678901')
        with self.assertRaises(BusinessError): emp(4, phone='12345')
        emp(5); emp(6)

    def test_stop_locks_account_in_one_transaction(self):
        admin = account(emp(1), 'adm', ADMIN)
        employee = emp(2); user = account(employee, 'sale', SALES)
        services.stop_employee(admin, employee, 'nghỉ việc', date(2025, 6, 1))
        employee.refresh_from_db(); user.refresh_from_db()
        self.assertEqual(employee.status, Employee.STOPPED)
        self.assertFalse(user.is_active)

    def test_stop_last_admin_rolls_back(self):
        employee = emp(1); user = account(employee, 'adm', ADMIN)
        with self.assertRaises(BusinessError):
            services.stop_employee(None, employee, 'nghỉ', date(2025, 6, 1))
        employee.refresh_from_db(); user.refresh_from_db()
        self.assertEqual(employee.status, Employee.WORKING)
        self.assertTrue(user.is_active)

    def test_stop_validation(self):
        employee = emp(1)
        with self.assertRaises(BusinessError): services.stop_employee(None, employee, '', date(2025, 6, 1))
        with self.assertRaises(BusinessError): services.stop_employee(None, employee, 'x', date(2024, 1, 1))

class AttendanceTests(TestCase):
    def setUp(self):
        self.employee = emp(1)
        self.user = account(self.employee, 'sale', SALES)
        self.admin = account(emp(2), 'adm', ADMIN)

    def test_check_in_out_flow(self):
        with self.assertRaises(BusinessError): services.check_out(self.user)
        services.check_in(self.user)
        with self.assertRaises(BusinessError): services.check_in(self.user)
        services.check_out(self.user)
        with self.assertRaises(BusinessError): services.check_out(self.user)
        self.assertEqual(Attendance.objects.filter(employee=self.employee).count(), 1)

    def test_user_without_employee_profile_rejected(self):
        loner = User.objects.create_user('loner', 'l@example.test', PW)
        with self.assertRaises(BusinessError): services.check_in(loner)

    def test_adjust_rules_and_history(self):
        day = date(2025, 3, 3)
        with self.assertRaises(BusinessError): services.adjust_attendance(self.admin, self.employee, day, time(17), time(8), 'sai')
        with self.assertRaises(BusinessError): services.adjust_attendance(self.admin, self.employee, day, time(8), time(17), '')
        with self.assertRaises(BusinessError): services.adjust_attendance(self.admin, self.employee, timezone.localdate().replace(year=2999), time(8), time(17), 'x')
        attendance = services.adjust_attendance(self.admin, self.employee, day, time(8), time(17), 'bổ sung')
        services.adjust_attendance(self.admin, self.employee, day, time(8, 30), time(17), 'sửa giờ vào')
        attendance.refresh_from_db()
        self.assertEqual(attendance.check_in, time(8, 30))
        history = AttendanceHistory.objects.filter(attendance=attendance).first()
        self.assertEqual((history.old_check_in, history.new_check_in), (time(8), time(8, 30)))
        self.assertEqual(AttendanceHistory.objects.filter(attendance=attendance).count(), 2)


class StaffViewsTests(TestCase):
    def _parse_forms(self, response):
        from html.parser import HTMLParser

        class _FormParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.forms = []
                self._current = None

            def handle_starttag(self, tag, attrs):
                attr_map = dict(attrs)
                if tag == "form":
                    self._current = {
                        "method": (attr_map.get("method") or "get").lower(),
                        "action": attr_map.get("action") or "",
                        "inputs": [],
                    }
                    self.forms.append(self._current)
                elif tag == "input" and self._current is not None:
                    self._current["inputs"].append(attr_map)

            def handle_endtag(self, tag):
                if tag == "form":
                    self._current = None

        parser = _FormParser()
        parser.feed(response.content.decode("utf-8"))
        return parser.forms

    def _assert_post_form_has_csrf(self, response, action_url):
        matching = [
            f for f in self._parse_forms(response)
            if f["method"] == "post" and f["action"] == action_url
        ]
        self.assertTrue(matching, f"Expected POST form with action={action_url!r}")
        for form in matching:
            csrf_inputs = [
                inp for inp in form["inputs"]
                if inp.get("type") == "hidden"
                and inp.get("name") == "csrfmiddlewaretoken"
                and inp.get("value")
            ]
            self.assertTrue(
                csrf_inputs,
                f"POST form with action={action_url!r} is missing its own csrfmiddlewaretoken",
            )
        return matching

    def setUp(self):
        from apps.accounts.roles import INVENTORY

        self.admin_emp = emp(1, full_name="Nguyễn Quản Trị", hire_date=date(2024, 5, 15))
        self.admin = account(self.admin_emp, "staff_admin", ADMIN)

        self.sales_emp = emp(2, full_name="Trần Bán Hàng", hire_date=date(2025, 1, 5))
        self.sales_user = account(self.sales_emp, "staff_sales", SALES)

        self.inv_emp = emp(3, full_name="Lê Thủ Kho", hire_date=date(2025, 2, 20))
        self.inv_user = account(self.inv_emp, "staff_inv", INVENTORY)

        self.no_role_user = User.objects.create_user("staff_norole", "nr@example.test", PW)
        self.unlinked_sales = User.objects.create_user("demo_sales", "ds@example.test", PW)
        self.unlinked_sales.groups.add(Group.objects.get(name=SALES))

    def test_anonymous_redirected_and_forbidden_roles_receive_403(self):
        from django.urls import reverse

        admin_only_gets = [
            reverse("staff:employee_list"),
            reverse("staff:employee_create"),
            reverse("staff:employee_detail", kwargs={"pk": self.sales_emp.pk}),
            reverse("staff:employee_edit", kwargs={"pk": self.sales_emp.pk}),
            reverse("staff:attendance_manage"),
            reverse("staff:attendance_adjust"),
        ]
        all_gets = admin_only_gets + [reverse("staff:attendance_me")]

        login_url = reverse("login")
        for url in all_gets:
            with self.subTest(anon_url=url):
                res = self.client.get(url)
                self.assertRedirects(res, f"{login_url}?next={url}", fetch_redirect_response=False)

        for forbidden_user in (self.sales_user, self.inv_user, self.no_role_user):
            self.client.force_login(forbidden_user)
            for url in admin_only_gets:
                with self.subTest(user=forbidden_user.username, url=url):
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, 403)
            res_stop = self.client.post(
                reverse("staff:employee_stop", kwargs={"pk": self.sales_emp.pk}),
                {"reason": "test", "stop_date": "2025-06-01"},
            )
            self.assertEqual(res_stop.status_code, 403)

        # User with no role gets 403 on attendance_me / check_in / check_out
        self.client.force_login(self.no_role_user)
        self.assertEqual(self.client.get(reverse("staff:attendance_me")).status_code, 403)
        self.assertEqual(self.client.post(reverse("staff:check_in")).status_code, 403)
        self.assertEqual(self.client.post(reverse("staff:check_out")).status_code, 403)

    def test_employee_list_renders_search_filter_and_empty_states(self):
        from django.urls import reverse

        stopped_emp = emp(4, full_name="Phạm Đã Nghỉ", hire_date=date(2024, 3, 1))
        services.stop_employee(self.admin, stopped_emp, "Chuyển nơi ở", date(2025, 3, 1))

        self.client.force_login(self.admin)
        url = reverse("staff:employee_list")

        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(res, "staff/employee_list.html")
        self.assertContains(res, "<title>Nhân viên | Quản lý Nhà sách</title>", html=True)
        self.assertContains(res, "Thêm nhân viên")
        self.assertContains(res, reverse("staff:employee_create"))
        self.assertContains(res, self.sales_emp.code)
        self.assertContains(res, "Trần Bán Hàng")
        self.assertContains(res, "05/01/2025")
        self.assertContains(res, "staff_sales")
        self.assertContains(res, reverse("staff:employee_detail", kwargs={"pk": self.sales_emp.pk}))
        self.assertNotContains(res, "Xóa bộ lọc")
        self.assertNotContains(res, "CN-04")
        self.assertNotContains(res, "CN04")
        self.assertNotContains(res, "sr-only")

        # Filter by q and status keeps values and shows clear link
        res_filtered = self.client.get(url, {"q": "Nghỉ", "status": Employee.STOPPED})
        self.assertEqual(res_filtered.status_code, 200)
        self.assertContains(res_filtered, 'value="Nghỉ"')
        self.assertContains(res_filtered, f'value="{Employee.STOPPED}" selected')
        self.assertContains(res_filtered, "Xóa bộ lọc")
        self.assertContains(res_filtered, stopped_emp.code)
        self.assertNotContains(res_filtered, self.sales_emp.code)

        # Empty filtered state
        res_empty_filter = self.client.get(url, {"q": "KhongTonTaiXYZ"})
        self.assertEqual(res_empty_filter.status_code, 200)
        self.assertContains(res_empty_filter, "Không tìm thấy nhân viên phù hợp")

        # Empty table state with zero employees
        superuser = User.objects.create_superuser("super_empty", "se@example.test", PW)
        Attendance.objects.all().delete()
        Employee.objects.all().delete()
        self.client.force_login(superuser)
        res_empty = self.client.get(url)
        self.assertEqual(res_empty.status_code, 200)
        self.assertContains(res_empty, "Chưa có hồ sơ nhân viên nào.")

    def test_employee_detail_working_stopped_empty_fields_and_null_actor_logs(self):
        from django.urls import reverse
        from apps.common.models import AuditLog

        self.client.force_login(self.admin)

        # WORKING employee with empty optional fields and null-actor AuditLog (created by emp() helper with actor=None)
        working_url = reverse("staff:employee_detail", kwargs={"pk": self.sales_emp.pk})
        res = self.client.get(working_url)
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(res, "staff/employee_detail.html")
        self.assertContains(res, self.sales_emp.code)
        self.assertContains(res, self.sales_emp.full_name)
        self.assertContains(res, "05/01/2025")
        self.assertContains(res, "staff_sales")
        self.assertContains(res, "—")
        self.assertContains(res, reverse("staff:employee_edit", kwargs={"pk": self.sales_emp.pk}))
        # Stop section is present, mentions locking linked account, and has its own CSRF token
        stop_url = reverse("staff:employee_stop", kwargs={"pk": self.sales_emp.pk})
        self._assert_post_form_has_csrf(res, stop_url)
        self.assertContains(res, "tài khoản liên kết")
        self.assertContains(res, "khóa")
        # Null actor log renders cleanly
        self.assertContains(res, "Tạo hồ sơ")

        # STOPPED employee shows stop_reason + stop_date and NO stop form
        services.stop_employee(self.admin, self.sales_emp, "Nghỉ việc cá nhân", date(2025, 6, 15))
        res_stopped = self.client.get(working_url)
        self.assertEqual(res_stopped.status_code, 200)
        self.assertContains(res_stopped, "Nghỉ việc cá nhân")
        self.assertContains(res_stopped, "15/06/2025")
        self.assertContains(res_stopped, "Đã ngừng hoạt động")
        self.assertContains(res_stopped, "staff_admin")
        self.assertNotContains(res_stopped, f'action="{stop_url}"')

        # Empty logs state
        AuditLog.objects.filter(target=f"employee:{self.sales_emp.pk}").delete()
        res_no_logs = self.client.get(working_url)
        self.assertEqual(res_no_logs.status_code, 200)
        self.assertContains(res_no_logs, "Chưa có lịch sử thay đổi nào.")

    def test_employee_create_and_edit_hr_form_errors_and_date_preservation(self):
        from django.urls import reverse

        self.client.force_login(self.admin)

        # GET create: no duplicate stars, cancel links to employee_list, no adjustment history section
        create_url = reverse("staff:employee_create")
        res_create = self.client.get(create_url)
        self.assertEqual(res_create.status_code, 200)
        self.assertTemplateUsed(res_create, "hr_form.html")
        self.assertContains(res_create, "<title>Thêm nhân viên | Quản lý Nhà sách</title>", html=True)
        self.assertContains(res_create, f'href="{reverse("staff:employee_list")}"')
        self.assertNotContains(res_create, "Họ tên *")
        self.assertNotContains(res_create, "Ngày vào làm *")
        self.assertNotContains(res_create, "Lịch sử điều chỉnh gần đây")

        # Failed submit on create (BusinessError non-field error) keeps date input value
        res_create_fail = self.client.post(
            create_url,
            {
                "full_name": "Nguyễn Thử Nghiệm",
                "phone": "12345",  # invalid phone triggers BusinessError
                "hire_date": "2025-04-12",
            },
        )
        self.assertEqual(res_create_fail.status_code, 200)
        self.assertContains(res_create_fail, "data-error-summary")
        self.assertContains(res_create_fail, "data-error-summary-autofocus")
        self.assertContains(
            res_create_fail,
            '<p class="error-summary__text">SĐT phải gồm 10 chữ số và bắt đầu bằng 0.</p>',
            html=True,
        )
        self.assertContains(res_create_fail, "SĐT phải gồm 10 chữ số")
        self.assertContains(res_create_fail, 'value="2025-04-12"')

        # Empty submit lists required fields in the shared error summary with links
        res_create_empty = self.client.post(
            create_url, {"full_name": "", "phone": "", "hire_date": ""}
        )
        self.assertEqual(res_create_empty.status_code, 200)
        self.assertContains(res_create_empty, "data-error-summary")
        self.assertContains(res_create_empty, "Còn 3 trường cần sửa")
        self.assertContains(res_create_empty, 'href="#id_full_name"')
        self.assertContains(res_create_empty, 'href="#id_phone"')
        self.assertContains(res_create_empty, 'href="#id_hire_date"')

        # GET edit keeps ISO hire_date value for <input type="date">
        edit_url = reverse("staff:employee_edit", kwargs={"pk": self.sales_emp.pk})
        res_edit = self.client.get(edit_url)
        self.assertEqual(res_edit.status_code, 200)
        self.assertTemplateUsed(res_edit, "hr_form.html")
        self.assertContains(res_edit, 'value="2025-01-05"')
        self.assertContains(res_edit, f'href="{reverse("staff:employee_list")}"')

        # Failed POST on edit preserves updated date value and shows error in summary
        res_edit_fail = self.client.post(
            edit_url,
            {
                "full_name": "Trần Bán Hàng",
                "phone": self.admin_emp.phone,  # duplicate phone triggers BusinessError
                "hire_date": "2025-03-19",
            },
        )
        self.assertEqual(res_edit_fail.status_code, 200)
        self.assertContains(res_edit_fail, "data-error-summary")
        self.assertContains(
            res_edit_fail,
            '<p class="error-summary__text">SĐT đã thuộc về nhân viên khác.</p>',
            html=True,
        )
        self.assertContains(res_edit_fail, "SĐT đã thuộc về nhân viên khác.")
        self.assertContains(res_edit_fail, 'value="2025-03-19"')

    def test_attendance_me_emp_none_working_button_states_stopped_and_filter(self):
        from django.urls import reverse

        me_url = reverse("staff:attendance_me")
        check_in_url = reverse("staff:check_in")
        check_out_url = reverse("staff:check_out")

        # 1. emp is None (demo account not linked to employee)
        self.client.force_login(self.unlinked_sales)
        res_none = self.client.get(me_url)
        self.assertEqual(res_none.status_code, 200)
        self.assertTemplateUsed(res_none, "staff/attendance_me.html")
        self.assertContains(res_none, "chưa được liên kết với hồ sơ nhân viên")
        self.assertNotContains(res_none, f'action="{check_in_url}"')
        self.assertNotContains(res_none, f'action="{check_out_url}"')

        # 2. Inventory staff can also view attendance_me
        self.client.force_login(self.inv_user)
        res_inv = self.client.get(me_url)
        self.assertEqual(res_inv.status_code, 200)
        self.assertContains(res_inv, self.inv_emp.code)

        # 3. WORKING, not checked in yet: only "Vào ca" button with its own CSRF, empty records, active period shown
        self.client.force_login(self.sales_user)
        res_before = self.client.get(me_url)
        self.assertEqual(res_before.status_code, 200)
        self._assert_post_form_has_csrf(res_before, check_in_url)
        self.assertContains(res_before, "Vào ca")
        self.assertNotContains(res_before, f'action="{check_out_url}"')
        df, dt = services.default_range()
        self.assertContains(res_before, df.strftime("%d/%m/%Y"))
        self.assertContains(res_before, dt.strftime("%d/%m/%Y"))
        self.assertContains(res_before, "Không có dữ liệu chấm công")

        # 4. WORKING, checked in but not out: only "Ra ca" button with its own CSRF
        services.check_in(self.sales_user)
        res_in = self.client.get(me_url)
        self.assertEqual(res_in.status_code, 200)
        self.assertNotContains(res_in, f'action="{check_in_url}"')
        self._assert_post_form_has_csrf(res_in, check_out_url)
        self.assertContains(res_in, "Ra ca")

        # 5. WORKING, checked in and out: neither button
        services.check_out(self.sales_user)
        res_done = self.client.get(me_url)
        self.assertEqual(res_done.status_code, 200)
        self.assertNotContains(res_done, f'action="{check_in_url}"')
        self.assertNotContains(res_done, f'action="{check_out_url}"')
        self.assertContains(res_done, "Đủ ca")

        # 6. Date filter updates active period and keeps values
        Attendance.objects.create(
            employee=self.sales_emp,
            work_date=date(2025, 2, 10),
            check_in=time(8, 0),
            check_out=time(17, 0),
        )
        res_filter = self.client.get(me_url, {"date_from": "2025-02-01", "date_to": "2025-02-28"})
        self.assertEqual(res_filter.status_code, 200)
        self.assertContains(res_filter, "01/02/2025")
        self.assertContains(res_filter, "28/02/2025")
        self.assertContains(res_filter, "10/02/2025")
        self.assertContains(res_filter, "Xóa bộ lọc")

        # 7. STOPPED employee (with active user account) sees neither button
        self.inv_emp.status = Employee.STOPPED
        self.inv_emp.save(update_fields=["status"])
        self.client.force_login(self.inv_user)
        res_stopped = self.client.get(me_url)
        self.assertEqual(res_stopped.status_code, 200)
        self.assertNotContains(res_stopped, f'action="{check_in_url}"')
        self.assertNotContains(res_stopped, f'action="{check_out_url}"')
        self.assertContains(res_stopped, "Đã ngừng hoạt động")

    def test_attendance_manage_iso_prefill_link_filter_and_empty_state(self):
        from django.urls import reverse

        self.client.force_login(self.admin)
        manage_url = reverse("staff:attendance_manage")
        adjust_url = reverse("staff:attendance_adjust")

        # Empty state
        res_empty = self.client.get(manage_url)
        self.assertEqual(res_empty.status_code, 200)
        self.assertTemplateUsed(res_empty, "staff/attendance_manage.html")
        self.assertContains(res_empty, adjust_url)
        self.assertContains(res_empty, "Không có dữ liệu chấm công phù hợp.")
        self.assertNotContains(res_empty, "sr-only")

        # Record shows ISO prefill link (?employee=<id>&work_date=YYYY-MM-DD), not dd/mm/yyyy
        work_day = date(2025, 3, 5)
        Attendance.objects.create(
            employee=self.sales_emp,
            work_date=work_day,
            check_in=time(8, 15),
            check_out=time(17, 30),
        )
        res = self.client.get(
            manage_url,
            {
                "employee": str(self.sales_emp.pk),
                "date_from": "2025-03-01",
                "date_to": "2025-03-31",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "05/03/2025")
        self.assertContains(
            res,
            f'href="{adjust_url}?employee={self.sales_emp.pk}&amp;work_date=2025-03-05"',
        )
        self.assertNotContains(res, "work_date=05/03/2025")
        self.assertContains(res, "Xóa bộ lọc")

    def test_attendance_adjust_prefill_failed_submit_and_history_with_null_editor(self):
        from django.urls import reverse

        self.client.force_login(self.admin)
        adjust_url = reverse("staff:attendance_adjust")

        # GET with ISO prefill query params + empty history state
        res_get = self.client.get(
            adjust_url,
            {"employee": str(self.sales_emp.pk), "work_date": "2025-03-05"},
        )
        self.assertEqual(res_get.status_code, 200)
        self.assertTemplateUsed(res_get, "hr_form.html")
        self.assertContains(res_get, 'value="2025-03-05"')
        self.assertContains(res_get, f'value="{self.sales_emp.pk}" selected')
        self.assertContains(res_get, f'href="{reverse("staff:attendance_manage")}"')
        self.assertContains(res_get, "Chưa có lịch sử điều chỉnh chấm công nào.")
        self.assertNotContains(res_get, "Lý do *")

        # Failed submit keeps date and time inputs and shows non-field error
        res_fail = self.client.post(
            adjust_url,
            {
                "employee": str(self.sales_emp.pk),
                "work_date": "2025-03-05",
                "check_in": "17:00",
                "check_out": "08:00",
                "reason": "Nhập nhầm giờ",
            },
        )
        self.assertEqual(res_fail.status_code, 200)
        self.assertContains(res_fail, "data-error-summary")
        self.assertContains(res_fail, "data-error-summary-autofocus")
        self.assertContains(
            res_fail,
            '<p class="error-summary__text">Giờ vào phải nhỏ hơn giờ ra.</p>',
            html=True,
        )
        self.assertContains(res_fail, "Giờ vào phải nhỏ hơn giờ ra.")
        self.assertContains(res_fail, 'value="2025-03-05"')
        self.assertContains(res_fail, 'value="17:00"')
        self.assertContains(res_fail, 'value="08:00"')

        # Missing required reason lists the field in the shared error summary with a link
        res_missing_reason = self.client.post(
            adjust_url,
            {
                "employee": str(self.sales_emp.pk),
                "work_date": "2025-03-05",
                "check_in": "08:00",
                "check_out": "17:00",
                "reason": "",
            },
        )
        self.assertEqual(res_missing_reason.status_code, 200)
        self.assertContains(res_missing_reason, "data-error-summary")
        self.assertContains(res_missing_reason, "Còn 1 trường cần sửa")
        self.assertContains(res_missing_reason, 'href="#id_reason"')

        # History entries including null old times and null edited_by
        services.adjust_attendance(
            None, self.sales_emp, date(2025, 3, 5), time(8, 0), time(17, 0), "Bổ sung hệ thống"
        )
        services.adjust_attendance(
            self.admin, self.sales_emp, date(2025, 3, 5), time(8, 30), time(17, 15), "Sửa giờ thực tế"
        )
        res_hist = self.client.get(adjust_url)
        self.assertEqual(res_hist.status_code, 200)
        self.assertContains(res_hist, f"{self.sales_emp.code} – {self.sales_emp.full_name}")
        self.assertContains(res_hist, "05/03/2025")
        self.assertContains(res_hist, "08:00")
        self.assertContains(res_hist, "08:30")
        self.assertContains(res_hist, "17:15")
        self.assertContains(res_hist, "Bổ sung hệ thống")
        self.assertContains(res_hist, "Sửa giờ thực tế")
        self.assertContains(res_hist, "staff_admin")
        self.assertContains(res_hist, "—")

    def test_post_flows_stop_employee_and_check_in_out_and_xss_escaping(self):
        from django.urls import reverse

        # Check-in then check-out POST flow updates buttons on attendance_me
        self.client.force_login(self.sales_user)
        me_url = reverse("staff:attendance_me")
        res_in = self.client.post(reverse("staff:check_in"), follow=True)
        self.assertRedirects(res_in, me_url)
        self.assertContains(res_in, "Đã vào ca lúc")
        self.assertContains(res_in, f'action="{reverse("staff:check_out")}"')
        self.assertNotContains(res_in, f'action="{reverse("staff:check_in")}"')

        res_out = self.client.post(reverse("staff:check_out"), follow=True)
        self.assertRedirects(res_out, me_url)
        self.assertContains(res_out, "Đã ra ca lúc")
        self.assertNotContains(res_out, f'action="{reverse("staff:check_in")}"')
        self.assertNotContains(res_out, f'action="{reverse("staff:check_out")}"')

        # Stop employee POST flow + XSS auto-escaping in reason and name
        xss_emp = emp(9, full_name="<b>Test</b>")
        self.client.force_login(self.admin)
        detail_url = reverse("staff:employee_detail", kwargs={"pk": xss_emp.pk})
        stop_url = reverse("staff:employee_stop", kwargs={"pk": xss_emp.pk})
        res_stop = self.client.post(
            stop_url,
            {"reason": "<script>alert(1)</script>", "stop_date": "2025-07-01"},
            follow=True,
        )
        self.assertRedirects(res_stop, detail_url)
        self.assertNotContains(res_stop, "<script>alert(1)</script>")
        self.assertContains(res_stop, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(res_stop, "<b>Test</b>")
        self.assertContains(res_stop, "&lt;b&gt;Test&lt;/b&gt;")
        self.assertNotContains(res_stop, f'action="{stop_url}"')

    def test_attendance_adjust_prefills_saved_times_preserves_seconds_and_handles_edge_cases(self):
        from django.urls import reverse

        self.client.force_login(self.admin)
        adjust_url = reverse("staff:attendance_adjust")

        # 1. Existing record with seconds is prefilled with exact HH:MM:SS and step="1"
        att = Attendance.objects.create(
            employee=self.sales_emp,
            work_date=date(2025, 3, 5),
            check_in=time(8, 15, 47),
            check_out=time(17, 22, 33),
        )
        res_prefill = self.client.get(
            adjust_url,
            {"employee": str(self.sales_emp.pk), "work_date": "2025-03-05"},
        )
        self.assertEqual(res_prefill.status_code, 200)
        forms_parsed = self._parse_forms(res_prefill)
        adjust_inputs = {
            inp.get("name"): inp
            for form in forms_parsed
            if form["action"] == ""
            for inp in form["inputs"]
        }
        self.assertEqual(adjust_inputs["check_in"].get("value"), "08:15:47")
        self.assertEqual(adjust_inputs["check_in"].get("step"), "1")
        self.assertEqual(adjust_inputs["check_out"].get("value"), "17:22:33")
        self.assertEqual(adjust_inputs["check_out"].get("step"), "1")

        # Submitting prefilled form changing only check_out preserves exact check_in seconds
        res_save = self.client.post(
            adjust_url,
            {
                "employee": str(self.sales_emp.pk),
                "work_date": "2025-03-05",
                "check_in": adjust_inputs["check_in"]["value"],
                "check_out": "18:00:00",
                "reason": "Sửa giờ ra ca",
            },
        )
        self.assertRedirects(res_save, reverse("staff:attendance_manage"))
        att.refresh_from_db()
        self.assertEqual(att.check_in, time(8, 15, 47))
        self.assertEqual(att.check_out, time(18, 0, 0))

        # 2. Record with null check_out prefills check_in only without error
        Attendance.objects.create(
            employee=self.sales_emp,
            work_date=date(2025, 3, 6),
            check_in=time(8, 5, 19),
            check_out=None,
        )
        res_null_out = self.client.get(
            adjust_url,
            {"employee": str(self.sales_emp.pk), "work_date": "2025-03-06"},
        )
        self.assertEqual(res_null_out.status_code, 200)
        null_out_inputs = {
            inp.get("name"): inp
            for form in self._parse_forms(res_null_out)
            if form["action"] == ""
            for inp in form["inputs"]
        }
        self.assertEqual(null_out_inputs["check_in"].get("value"), "08:05:19")
        self.assertIsNone(null_out_inputs["check_out"].get("value"))

        # 3. Record with both null times prefills neither time without error
        Attendance.objects.create(
            employee=self.sales_emp,
            work_date=date(2025, 3, 7),
            check_in=None,
            check_out=None,
        )
        res_both_null = self.client.get(
            adjust_url,
            {"employee": str(self.sales_emp.pk), "work_date": "2025-03-07"},
        )
        self.assertEqual(res_both_null.status_code, 200)
        both_null_inputs = {
            inp.get("name"): inp
            for form in self._parse_forms(res_both_null)
            if form["action"] == ""
            for inp in form["inputs"]
        }
        self.assertIsNone(both_null_inputs["check_in"].get("value"))
        self.assertIsNone(both_null_inputs["check_out"].get("value"))

        # 4. Missing record, non-existent employee, malformed & overflow query values all return 200
        edge_queries = [
            {"employee": str(self.sales_emp.pk), "work_date": "2025-03-08"},
            {"employee": "999999", "work_date": "2025-03-05"},
            {"employee": "abc", "work_date": "2025-03-05"},
            {"employee": "999999999999999999999999999999", "work_date": "2025-03-05"},
            {"employee": str(self.sales_emp.pk), "work_date": "not-a-date"},
            {"employee": str(self.sales_emp.pk), "work_date": "2025-13-99"},
            {"employee": "abc", "work_date": "2025-13-99"},
        ]
        for query in edge_queries:
            with self.subTest(query=query):
                res_edge = self.client.get(adjust_url, query)
                self.assertEqual(res_edge.status_code, 200)

    def test_attendance_adjust_history_displays_seconds(self):
        from django.urls import reverse

        self.client.force_login(self.admin)
        Attendance.objects.create(
            employee=self.sales_emp,
            work_date=date(2025, 3, 10),
            check_in=time(8, 15, 47),
            check_out=time(17, 5, 9),
        )
        services.adjust_attendance(
            self.admin,
            self.sales_emp,
            date(2025, 3, 10),
            time(8, 15, 0),
            time(17, 5, 9),
            "Chỉnh tròn phút giờ vào",
        )
        res = self.client.get(reverse("staff:attendance_adjust"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "08:15:47")
        self.assertContains(res, "08:15:00")
        self.assertContains(res, "17:05:09")

    def test_staff_and_attendance_ui_redesign_badges_cards_and_filters(self):
        from django.urls import reverse

        stopped_emp = emp(9, full_name="Lê Đã Nghỉ", hire_date=date(2024, 1, 1))
        account(stopped_emp, "stopped_staff_u", SALES)
        services.stop_employee(self.admin, stopped_emp, "Chuyển công tác", date(2025, 2, 1))

        self.client.force_login(self.admin)

        # Employee list: card, primary cell, ARIA roles, dot status badges (working=green, stopped=neutral, locked=neutral).
        emp_url = reverse("staff:employee_list")
        emp_html = self.client.get(emp_url).content.decode("utf-8")
        self.assertIn("list-filter-bar", emp_html)
        self.assertIn("list-results-card", emp_html)
        self.assertIn("list-table--cards", emp_html)
        self.assertIn('role="table"', emp_html)
        self.assertIn('data-label="SĐT"', emp_html)
        self.assertIn('data-label="Ngày vào làm"', emp_html)
        self.assertIn('data-label="Tài khoản"', emp_html)
        self.assertRegex(
            emp_html,
            r'<td[^>]*data-label="Tài khoản"[^>]*>[\s\S]*?<span class="list-table__value">[\s\S]*?stopped_staff_u[\s\S]*?Đã khóa[\s\S]*?</span>',
        )
        self.assertIn('<span class="badge badge--dot badge--success">Đang làm việc</span>', emp_html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Đã ngừng hoạt động</span>', emp_html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Đã khóa</span>', emp_html)
        self.assertNotIn("badge--danger", emp_html)
        self.assertNotContains(self.client.get(emp_url, {"q": "   ", "status": "   "}), "Xóa bộ lọc")

        # Employee detail: dot badges for employee & linked user, card table for logs.
        detail_html = self.client.get(
            reverse("staff:employee_detail", kwargs={"pk": stopped_emp.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--neutral">Đã ngừng hoạt động</span>', detail_html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Đã khóa</span>', detail_html)
        self.assertNotIn("badge--danger", detail_html)
        self.assertIn("list-table--cards", detail_html)
        self.assertIn('data-label="Chi tiết"', detail_html)

        # Attendance manage: Đủ ca (green), Chưa ra ca (yellow warning), Chưa đủ dữ liệu (yellow warning).
        Attendance.objects.create(
            employee=self.sales_emp, work_date=date(2025, 4, 1), check_in=time(8, 0), check_out=time(17, 0)
        )
        Attendance.objects.create(
            employee=self.sales_emp, work_date=date(2025, 4, 2), check_in=time(8, 0), check_out=None
        )
        Attendance.objects.create(
            employee=self.sales_emp, work_date=date(2025, 4, 3), check_in=None, check_out=None
        )
        manage_url = reverse("staff:attendance_manage")
        manage_res = self.client.get(
            manage_url, {"date_from": "2025-04-01", "date_to": "2025-04-30"}
        )
        manage_html = manage_res.content.decode("utf-8")
        self.assertIn("list-results-card", manage_html)
        self.assertIn("list-table--cards", manage_html)
        self.assertIn('<span class="badge badge--dot badge--success">Đủ ca</span>', manage_html)
        self.assertIn('<span class="badge badge--dot badge--warning">Chưa ra ca</span>', manage_html)
        self.assertIn('<span class="badge badge--dot badge--warning">Chưa đủ dữ liệu</span>', manage_html)
        self.assertIn('data-label="Giờ vào"', manage_html)
        self.assertIn('data-label="Giờ ra"', manage_html)
        self.assertNotContains(
            self.client.get(manage_url, {"employee": "", "date_from": "", "date_to": ""}),
            "Xóa bộ lọc",
        )
        self.assertContains(
            self.client.get(manage_url, {"date_from": "not-a-date"}),
            "Xóa bộ lọc",
        )

        # Personal attendance: Chưa vào ca (neutral), Đang trong ca (green), Đã hoàn thành ca (green), and filter clear button.
        self.client.force_login(self.sales_user)
        me_url = reverse("staff:attendance_me")
        before_html = self.client.get(me_url).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--neutral">Chưa vào ca</span>', before_html)
        self.assertIn("list-results-card", before_html)
        self.assertIn("list-table--cards", before_html)
        self.assertNotIn("Xóa bộ lọc", before_html)
        self.assertNotContains(
            self.client.get(me_url, {"date_from": "", "date_to": ""}),
            "Xóa bộ lọc",
        )
        self.assertContains(
            self.client.get(me_url, {"date_from": "not-a-date"}),
            "Xóa bộ lọc",
        )

        services.check_in(self.sales_user)
        in_html = self.client.get(me_url).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--success">Đang trong ca</span>', in_html)

        services.check_out(self.sales_user)
        done_html = self.client.get(me_url).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--success">Đã hoàn thành ca</span>', done_html)

        hist_html = self.client.get(
            me_url, {"date_from": "2025-04-01", "date_to": "2025-04-30"}
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--success">Đủ ca</span>', hist_html)
        self.assertIn('<span class="badge badge--dot badge--warning">Chưa ra ca</span>', hist_html)
        self.assertIn('<span class="badge badge--dot badge--warning">Chưa đủ dữ liệu</span>', hist_html)

        # Adjustment history on hr_form.html uses card table + primary cell + two nowrap chunks with arrow attached.
        self.client.force_login(self.admin)
        services.adjust_attendance(
            self.admin, self.sales_emp, date(2025, 4, 2), time(8, 0), time(17, 0), "Bổ sung giờ ra"
        )
        services.adjust_attendance(
            self.admin, self.sales_emp, date(2025, 4, 4), time(8, 0), time(17, 0), "Tạo mới chấm công"
        )
        adj_html = self.client.get(reverse("staff:attendance_adjust")).content.decode("utf-8")
        self.assertIn("list-table--cards", adj_html)
        self.assertIn("list-table__primary", adj_html)
        self.assertIn("list-table__nowrap-chunk", adj_html)
        self.assertIn('data-label="Giờ cũ → Giờ mới"', adj_html)
        self.assertIn('data-label="Lý do"', adj_html)
        self.assertRegex(
            adj_html,
            r'<td[^>]*data-label="Giờ cũ → Giờ mới"[^>]*>\s*<span class="list-table__nowrap-chunk">—</span>\s*<span class="list-table__nowrap-chunk">&rarr; 08:00:00 – 17:00:00</span>\s*</td>',
        )
        self.assertRegex(
            adj_html,
            r'<td[^>]*data-label="Giờ cũ → Giờ mới"[^>]*>\s*<span class="list-table__nowrap-chunk">08:00:00 – —</span>\s*<span class="list-table__nowrap-chunk">&rarr; 08:00:00 – 17:00:00</span>\s*</td>',
        )



