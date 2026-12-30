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

    def _assert_flash_message(self, response, expected_level: str, expected_text: str):
        msgs = list(response.context["messages"])
        self.assertEqual(
            [(m.level_tag, m.message) for m in msgs],
            [(expected_level, expected_text)],
        )
        self.assertContains(response, f"alert--{expected_level}")
        self.assertContains(
            response,
            f'<p class="alert__text">{expected_text}</p>',
            html=True,
        )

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

        # Failed submit on create reports phone error at its field and keeps date input value
        res_create_fail = self.client.post(
            create_url,
            {
                "full_name": "Nguyễn Thử Nghiệm",
                "phone": "12345",  # invalid phone reported on phone field
                "hire_date": "2025-04-12",
            },
        )
        self.assertEqual(res_create_fail.status_code, 200)
        self.assertContains(res_create_fail, "data-error-summary")
        self.assertContains(res_create_fail, "data-error-summary-autofocus")
        self.assertContains(res_create_fail, 'href="#id_phone"')
        self.assertContains(res_create_fail, 'id="id_phone_error"')
        self.assertEqual(
            res_create_fail.context["form"].errors["phone"],
            ["SĐT phải gồm 10 chữ số và bắt đầu bằng 0."],
        )
        self.assertContains(res_create_fail, "SĐT phải gồm 10 chữ số")
        self.assertContains(res_create_fail, 'value="2025-04-12"')

        # Empty submit lists required fields in the shared error summary with links
        res_create_empty = self.client.post(
            create_url, {"full_name": "", "phone": "", "hire_date": ""}
        )
        self.assertEqual(res_create_empty.status_code, 200)
        self.assertContains(res_create_empty, "data-error-summary")
        self.assertContains(res_create_empty, "Vui lòng kiểm tra 3 mục bên dưới")
        self.assertContains(res_create_empty, 'href="#id_full_name"')
        self.assertContains(res_create_empty, 'href="#id_phone"')
        self.assertContains(res_create_empty, 'href="#id_hire_date"')

        # GET edit prefills hire_date in dd/mm/yyyy format
        edit_url = reverse("staff:employee_edit", kwargs={"pk": self.sales_emp.pk})
        res_edit = self.client.get(edit_url)
        self.assertEqual(res_edit.status_code, 200)
        self.assertTemplateUsed(res_edit, "hr_form.html")
        self.assertContains(res_edit, 'value="05/01/2025"')
        self.assertContains(res_edit, f'href="{reverse("staff:employee_list")}"')

        # Failed POST on edit preserves updated date value and reports duplicate phone at its field
        res_edit_fail = self.client.post(
            edit_url,
            {
                "full_name": "Trần Bán Hàng",
                "phone": self.admin_emp.phone,  # duplicate phone reported on phone field
                "hire_date": "2025-03-19",
            },
        )
        self.assertEqual(res_edit_fail.status_code, 200)
        self.assertContains(res_edit_fail, "data-error-summary")
        self.assertContains(res_edit_fail, 'href="#id_phone"')
        self.assertContains(res_edit_fail, 'id="id_phone_error"')
        self.assertEqual(
            res_edit_fail.context["form"].errors["phone"],
            ["SĐT đã thuộc về nhân viên khác."],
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
            f'href="{adjust_url}?employee={self.sales_emp.pk}&amp;work_date=2025-03-05'
            f'&amp;list_employee={self.sales_emp.pk}&amp;list_date_from=2025-03-01&amp;list_date_to=2025-03-31"',
        )
        self.assertNotContains(res, "work_date=05/03/2025")
        self.assertContains(res, "Xóa bộ lọc")

    def test_attendance_adjust_prefill_failed_submit_and_history_with_null_editor(self):
        from django.urls import reverse

        self.client.force_login(self.admin)
        adjust_url = reverse("staff:attendance_adjust")

        # GET with ISO prefill query params renders dd/mm/yyyy + empty history state
        res_get = self.client.get(
            adjust_url,
            {"employee": str(self.sales_emp.pk), "work_date": "2025-03-05"},
        )
        self.assertEqual(res_get.status_code, 200)
        self.assertTemplateUsed(res_get, "hr_form.html")
        self.assertContains(res_get, 'value="05/03/2025"')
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
        self.assertContains(res_missing_reason, "Vui lòng kiểm tra 1 mục bên dưới")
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

        # 1. Existing record with seconds is prefilled with exact HH:MM:SS in 24-hour text input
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
        self.assertEqual(adjust_inputs["check_in"].get("type"), "text")
        self.assertEqual(adjust_inputs["check_out"].get("value"), "17:22:33")
        self.assertEqual(adjust_inputs["check_out"].get("type"), "text")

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

    def test_stop_employee_invalid_post_rerenders_bound_form_and_handles_already_stopped_and_messages(self):
        from urllib.parse import quote
        from django.urls import reverse

        self.client.force_login(self.admin)
        kw = "Trần"
        ctx_query = f"q={quote(kw)}&status=working&page=2"
        stop_url = f"{reverse('staff:employee_stop', kwargs={'pk': self.sales_emp.pk})}?{ctx_query}"
        detail_url = f"{reverse('staff:employee_detail', kwargs={'pk': self.sales_emp.pk})}?{ctx_query}"

        # 1. GET stays 405
        self.assertEqual(self.client.get(stop_url).status_code, 405)

        # 2. Missing / invalid fields -> HTTP 200 re-render, typed values kept, field errors & summary, no flash message
        res_invalid = self.client.post(
            stop_url,
            {"reason": "   ", "stop_date": "not-a-date"},
        )
        self.assertEqual(res_invalid.status_code, 200)
        self.assertTemplateUsed(res_invalid, "staff/employee_detail.html")
        self.assertContains(res_invalid, "data-error-summary")
        self.assertContains(res_invalid, 'id="id_reason_error"')
        self.assertContains(res_invalid, 'id="id_stop_date_error"')
        self.assertContains(res_invalid, 'value="   "')
        self.assertContains(res_invalid, 'value="not-a-date"')
        self.assertEqual(list(res_invalid.context["messages"]), [])
        # Context survives on re-rendered error page
        self.assertContains(res_invalid, f'href="{reverse("staff:employee_list")}?{ctx_query.replace("&", "&amp;")}"')
        self.assertContains(res_invalid, f'action="{stop_url.replace("&", "&amp;")}"')
        # Stop button keeps solid red danger variant
        self.assertContains(res_invalid, "btn--danger")

        # 3. Business error (stop_date < hire_date) -> HTTP 200 re-render, typed reason & date kept, error in summary, no flash message
        res_biz = self.client.post(
            stop_url,
            {"reason": "Nghỉ trước ngày vào làm", "stop_date": "2024-01-01"},
        )
        self.assertEqual(res_biz.status_code, 200)
        self.assertContains(res_biz, "data-error-summary")
        self.assertContains(
            res_biz,
            '<p class="error-summary__text">Ngày nghỉ không được trước ngày vào làm.</p>',
            html=True,
        )
        self.assertContains(res_biz, 'value="Nghỉ trước ngày vào làm"')
        self.assertContains(res_biz, 'value="2024-01-01"')
        self.assertEqual(list(res_biz.context["messages"]), [])

        # 3b. Business error from linked account lock (stopping own admin employee) rolls back & shows in summary
        res_self_stop = self.client.post(
            reverse("staff:employee_stop", kwargs={"pk": self.admin_emp.pk}),
            {"reason": "Tự ngừng", "stop_date": "2025-06-10"},
        )
        self.assertEqual(res_self_stop.status_code, 200)
        self.assertContains(res_self_stop, "data-error-summary")
        self.assertContains(res_self_stop, "Bạn không thể tự khóa tài khoản của chính mình.")
        self.assertContains(res_self_stop, 'value="Tự ngừng"')
        self.assertContains(res_self_stop, 'value="2025-06-10"')
        self.assertEqual(list(res_self_stop.context["messages"]), [])
        self.admin_emp.refresh_from_db()
        self.assertEqual(self.admin_emp.status, Employee.WORKING)

        # 4. Success WITH active linked account -> redirects to detail with context & names code + username
        res_ok_linked = self.client.post(
            stop_url,
            {"reason": "Chuyển công tác", "stop_date": "2025-06-10"},
            follow=True,
        )
        self.assertRedirects(res_ok_linked, detail_url)
        self._assert_flash_message(
            res_ok_linked,
            "success",
            f"Đã ngừng hoạt động nhân viên {self.sales_emp.code} và khóa tài khoản liên kết {self.sales_user.username}.",
        )

        # 5. Already stopped employee -> error message is still visible (never lost silently)
        res_already = self.client.post(
            stop_url,
            {"reason": "Thử lại", "stop_date": "2025-06-12"},
            follow=True,
        )
        self.assertRedirects(res_already, detail_url)
        self._assert_flash_message(res_already, "error", "Nhân viên này đã ngừng hoạt động.")

        # 6. Success WITHOUT linked account -> does NOT claim an account was locked
        unlinked_emp = emp(20, full_name="Võ Không Tài Khoản", hire_date=date(2025, 1, 1))
        res_ok_unlinked = self.client.post(
            reverse("staff:employee_stop", kwargs={"pk": unlinked_emp.pk}),
            {"reason": "Hết hợp đồng", "stop_date": "2025-06-15"},
            follow=True,
        )
        self.assertRedirects(
            res_ok_unlinked,
            reverse("staff:employee_detail", kwargs={"pk": unlinked_emp.pk}),
        )
        self._assert_flash_message(
            res_ok_unlinked,
            "success",
            f"Đã ngừng hoạt động nhân viên {unlinked_emp.code}.",
        )

        # 7. Success WITH already-locked linked account -> does NOT claim an account was locked
        locked_linked_emp = emp(21, full_name="Đặng Tài Khoản Đã Khóa", hire_date=date(2025, 1, 1))
        locked_u = account(locked_linked_emp, "already_locked_u", SALES)
        locked_u.is_active = False
        locked_u.save(update_fields=["is_active"])
        res_ok_locked = self.client.post(
            reverse("staff:employee_stop", kwargs={"pk": locked_linked_emp.pk}),
            {"reason": "Nghỉ việc", "stop_date": "2025-06-15"},
            follow=True,
        )
        self._assert_flash_message(
            res_ok_locked,
            "success",
            f"Đã ngừng hoạt động nhân viên {locked_linked_emp.code}.",
        )

    def test_employee_list_pagination_query_count_and_context_round_trips(self):
        from urllib.parse import quote_plus
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from django.urls import reverse

        self.client.force_login(self.admin)
        list_url = reverse("staff:employee_list")

        with CaptureQueriesContext(connection) as small_ctx:
            res_small = self.client.get(list_url)
        small_query_count = len(small_ctx)
        self.assertGreater(small_query_count, 0)
        self.assertEqual(res_small.status_code, 200)
        self.assertEqual(len(res_small.context["emps"]), 3)
        self.assertContains(
            res_small,
            "Hiển thị <strong>1–3</strong> trong tổng số <strong>3</strong> nhân viên.",
            html=True,
        )

        # Create 25 Vietnamese employees -> 28 total
        extra_emps = []
        for idx in range(10, 35):
            extra_emps.append(
                emp(idx, full_name=f"Nguyễn Đạt {idx:02d}", hire_date=date(2025, 1, 1))
            )

        with self.assertNumQueries(small_query_count):
            res_p1 = self.client.get(list_url)
        self.assertEqual(res_p1.status_code, 200)
        self.assertEqual(len(res_p1.context["emps"]), 20)
        self.assertContains(
            res_p1,
            "Hiển thị <strong>1–20</strong> trong tổng số <strong>28</strong> nhân viên.",
            html=True,
        )
        self.assertContains(res_p1, 'href="?page=2"')

        # Filtered Vietnamese keyword + status + page 2
        kw = "Nguyễn Đạt"
        encoded_kw = quote_plus(kw)
        res_f2 = self.client.get(list_url, {"q": kw, "status": Employee.WORKING, "page": "2"})
        self.assertEqual(res_f2.status_code, 200)
        self.assertEqual(len(res_f2.context["emps"]), 5)
        self.assertContains(
            res_f2,
            "Tìm thấy <strong>25</strong> nhân viên phù hợp (hiển thị 21–25).",
            html=True,
        )
        self.assertContains(res_f2, f'href="?q={encoded_kw}&amp;status=working&amp;page=1"')

        target = extra_emps[-1]
        expected_list_return = f"{list_url}?q={encoded_kw}&status=working&page=2"
        expected_detail = f"{reverse('staff:employee_detail', kwargs={'pk': target.pk})}?q={encoded_kw}&status=working&page=2"
        edit_from_list = f"{reverse('staff:employee_edit', kwargs={'pk': target.pk})}?q={encoded_kw}&status=working&page=2"
        edit_from_detail = f"{edit_from_list}&from=detail"

        # List links carry context: Chi tiết -> detail, Sửa -> edit without from=detail
        self.assertContains(res_f2, f'href="{expected_detail.replace("&", "&amp;")}"')
        self.assertContains(res_f2, f'href="{edit_from_list.replace("&", "&amp;")}"')

        # Detail -> Danh sách returns to filtered list page 2; Cập nhật carries from=detail
        res_detail = self.client.get(expected_detail)
        self.assertEqual(res_detail.status_code, 200)
        self.assertContains(res_detail, f'href="{expected_list_return.replace("&", "&amp;")}"')
        self.assertContains(res_detail, f'href="{edit_from_detail.replace("&", "&amp;")}"')

        # Edit opened from detail -> Hủy & Quay lại go to detail (with context); save goes to detail (with context)
        res_edit_detail = self.client.get(edit_from_detail)
        self.assertEqual(res_edit_detail.status_code, 200)
        self.assertContains(res_edit_detail, f'href="{expected_detail.replace("&", "&amp;")}"', count=2)

        res_save = self.client.post(
            edit_from_detail,
            {
                "full_name": target.full_name,
                "phone": target.phone,
                "hire_date": "2025-02-01",
                "email": "dat@nhasach.vn",
            },
            follow=True,
        )
        self.assertRedirects(res_save, expected_detail)
        self._assert_flash_message(
            res_save,
            "success",
            f"Đã cập nhật hồ sơ nhân viên {target.code}.",
        )
        self.assertContains(res_save, f'href="{expected_list_return.replace("&", "&amp;")}"')

        # Edit opened with "Sửa" directly from list -> Hủy & Quay lại go to list (with context); save still goes to detail
        res_edit_list = self.client.get(edit_from_list)
        self.assertEqual(res_edit_list.status_code, 200)
        self.assertContains(res_edit_list, f'href="{expected_list_return.replace("&", "&amp;")}"', count=2)
        res_save_list = self.client.post(
            edit_from_list,
            {
                "full_name": target.full_name,
                "phone": target.phone,
                "hire_date": "2025-02-02",
            },
        )
        self.assertRedirects(res_save_list, expected_detail)

        # Empty result has NO "0–0"
        res_empty = self.client.get(list_url, {"q": "KhongCoAi999"})
        self.assertEqual(res_empty.status_code, 200)
        self.assertNotContains(res_empty, "0–0")
        self.assertNotContains(res_empty, "list-results-card__summary")

        # Invalid/malicious params never 500 and never open-redirect
        for bad_params in (
            {"page": "abc"},
            {"page": "0"},
            {"page": "-3"},
            {"page": "9999999999999999"},
            {"page": "\x00"},
            {"page": "١٢"},
            {"q": "a\x00b"},
            {"q": "a" * 300},
            {"status": "bogus"},
        ):
            with self.subTest(bad_params=bad_params):
                self.assertEqual(self.client.get(list_url, bad_params).status_code, 200)

        res_evil = self.client.get(
            reverse("staff:employee_detail", kwargs={"pk": target.pk}),
            {"next": "https://evil.example", "q": "x\x00y", "status": "bad", "page": "١٢"},
        )
        self.assertEqual(res_evil.status_code, 200)
        self.assertNotContains(res_evil, "evil.example")
        self.assertContains(res_evil, f'href="{list_url}"')

    def test_attendance_filters_validation_invalid_state_and_alert_roles(self):
        from datetime import timedelta
        from unittest import mock
        from django.urls import reverse

        fixed_today = date(2026, 12, 24)  # default period: 2026-12-01 .. 2026-12-24
        Attendance.objects.create(
            employee=self.sales_emp,
            work_date=date(2026, 12, 10),
            check_in=time(8, 0),
            check_out=time(17, 0),
        )

        # Personal attendance blocking warnings use role="alert"
        self.client.force_login(self.unlinked_sales)
        res_unlinked = self.client.get(reverse("staff:attendance_me"))
        self.assertContains(res_unlinked, '<div class="alert alert--warning" role="alert">')
        self.assertNotContains(res_unlinked, 'class="alert alert--warning" role="status"')

        self.inv_emp.status = Employee.STOPPED
        self.inv_emp.save(update_fields=["status"])
        self.client.force_login(self.inv_user)
        res_stopped = self.client.get(reverse("staff:attendance_me"))
        self.assertContains(res_stopped, '<div class="alert alert--warning" role="alert">')
        self.assertNotContains(res_stopped, 'class="alert alert--warning" role="status"')

        # Test invalid filter states on BOTH attendance_me and attendance_manage
        invalid_cases = [
            # Explicit reversed range
            ("explicit_reversed", {"date_from": "2026-12-20", "date_to": "2026-12-10"}, "Đến ngày phải sau hoặc bằng Từ ngày."),
            # Only date_from after default_to (today) -> effective range would be reversed
            ("only_from_after_today", {"date_from": "2026-12-31"}, "Đến ngày phải sau hoặc bằng Từ ngày."),
            # Only date_to before default_from (first day of month) -> effective range would be reversed
            ("only_to_before_month_start", {"date_to": "2026-11-15"}, "Đến ngày phải sau hoặc bằng Từ ngày."),
            # Syntax invalid date
            ("syntax_invalid", {"date_from": "not-a-date"}, None),
        ]

        with mock.patch("apps.staff.services.timezone.localdate", return_value=fixed_today):
            for user, url_name in (
                (self.sales_user, "staff:attendance_me"),
                (self.admin, "staff:attendance_manage"),
            ):
                self.client.force_login(user)
                url = reverse(url_name)
                for case_name, params, expected_date_to_err in invalid_cases:
                    with self.subTest(view=url_name, case=case_name):
                        res = self.client.get(url, params)
                        self.assertEqual(res.status_code, 200)
                        # No records, no "Kỳ hiển thị", no focus-stealing error summary
                        self.assertEqual(res.context["records"], [])
                        self.assertNotContains(res, "Kỳ hiển thị")
                        self.assertNotContains(res, "10/12/2026")
                        self.assertNotContains(res, "data-error-summary")
                        # Empty-state tells user to fix filter, typed values & Xóa bộ lọc kept
                        self.assertContains(res, "Bộ lọc chưa hợp lệ")
                        self.assertContains(res, "Xóa bộ lọc")
                        for val in params.values():
                            self.assertContains(res, f'value="{val}"')
                        if expected_date_to_err:
                            self.assertContains(res, 'id="id_date_to_error"')
                            self.assertContains(res, expected_date_to_err)
                        # Personal page today card still works even with invalid filter
                        if url_name == "staff:attendance_me":
                            self.assertContains(res, "Chấm công hôm nay")
                            self.assertContains(res, f'action="{reverse("staff:check_in")}"')

            # Today's check-in POST still works on personal page
            self.client.force_login(self.sales_user)
            res_ci = self.client.post(reverse("staff:check_in"))
            self.assertRedirects(res_ci, reverse("staff:attendance_me"))

            # Malformed employee filter values on attendance_manage never 500
            self.client.force_login(self.admin)
            manage_url = reverse("staff:attendance_manage")
            for bad_emp in ("999999999999999999999999999", "١٢٣", "\x00", "abc"):
                with self.subTest(bad_emp=bad_emp):
                    res_bad = self.client.get(manage_url, {"employee": bad_emp})
                    self.assertEqual(res_bad.status_code, 200)
                    self.assertEqual(res_bad.context["records"], [])
                    self.assertNotContains(res_bad, "Kỳ hiển thị")

    def test_attendance_pagination_query_count_non_iso_dates_and_adjust_context(self):
        from datetime import timedelta
        from unittest import mock
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from django.urls import reverse

        fixed_today = date(2026, 12, 24)
        base_day = date(2026, 12, 1)
        me_url = reverse("staff:attendance_me")
        manage_url = reverse("staff:attendance_manage")
        adjust_url = reverse("staff:attendance_adjust")

        # Seed only a few rows first (2 for sales_emp + 1 for inv_emp = 3 total)
        # so few-row query counts can be compared against full 20-row pages.
        for day_offset in range(2):
            Attendance.objects.create(
                employee=self.sales_emp,
                work_date=base_day + timedelta(days=day_offset),
                check_in=time(8, 0),
                check_out=time(17, 0),
            )
        Attendance.objects.create(
            employee=self.inv_emp,
            work_date=date(2026, 12, 15),
            check_in=time(8, 5),
            check_out=time(17, 5),
        )

        with mock.patch("apps.staff.services.timezone.localdate", return_value=fixed_today):
            # Capture baseline query counts immediately when only a few rows are displayed
            self.client.force_login(self.sales_user)
            with CaptureQueriesContext(connection) as me_few_ctx:
                res_me_few = self.client.get(me_url)
            me_few_query_count = len(me_few_ctx)
            self.assertGreater(me_few_query_count, 0)
            self.assertEqual(res_me_few.status_code, 200)
            self.assertEqual(len(res_me_few.context["records"]), 2)

            self.client.force_login(self.admin)
            with CaptureQueriesContext(connection) as manage_few_ctx:
                res_manage_few = self.client.get(manage_url)
            manage_few_query_count = len(manage_few_ctx)
            self.assertGreater(manage_few_query_count, 0)
            self.assertEqual(res_manage_few.status_code, 200)
            self.assertEqual(len(res_manage_few.context["records"]), 3)

            # Now expand to > 20 rows for sales_emp (24 total) and across employees (35 total)
            for day_offset in range(2, 24):
                Attendance.objects.create(
                    employee=self.sales_emp,
                    work_date=base_day + timedelta(days=day_offset),
                    check_in=time(8, 0),
                    check_out=time(17, 0),
                )
            extra_emp = emp(30, full_name="Phạm Query", hire_date=date(2025, 1, 1))
            for day_offset in range(10):
                Attendance.objects.create(
                    employee=extra_emp,
                    work_date=base_day + timedelta(days=day_offset),
                    check_in=time(8, 0),
                    check_out=time(17, 0),
                )

            # 1. Personal attendance: full 20-row page matches 2-row query count + pagination + non-ISO dates
            self.client.force_login(self.sales_user)
            with self.assertNumQueries(me_few_query_count):
                res_me_p1 = self.client.get(me_url)
            self.assertEqual(res_me_p1.status_code, 200)
            self.assertEqual(len(res_me_p1.context["records"]), 20)
            self.assertContains(
                res_me_p1,
                "Hiển thị <strong>1–20</strong> trong tổng số <strong>24</strong> bản ghi chấm công.",
            )
            self.assertContains(res_me_p1, "01/12/2026 – 24/12/2026")
            self.assertContains(res_me_p1, 'href="?page=2"')

            res_me_p2 = self.client.get(me_url, {"page": "2"})
            self.assertEqual(len(res_me_p2.context["records"]), 4)
            self.assertContains(
                res_me_p2,
                "Hiển thị <strong>21–24</strong> trong tổng số <strong>24</strong> bản ghi chấm công.",
            )

            # dd/mm/yyyy dates survive as ISO in personal attendance pagination links
            res_me_non_iso = self.client.get(
                me_url, {"date_from": "01/12/2026", "date_to": "24/12/2026"}
            )
            self.assertEqual(res_me_non_iso.status_code, 200)
            self.assertContains(
                res_me_non_iso,
                "Tìm thấy <strong>24</strong> bản ghi chấm công phù hợp (hiển thị 1–20).",
            )
            self.assertContains(res_me_non_iso, 'href="?date_from=2026-12-01&amp;date_to=2026-12-24&amp;page=2"')

            # Valid empty result keeps "Kỳ hiển thị" and has NO "0–0"
            res_me_empty = self.client.get(me_url, {"date_from": "2024-01-01", "date_to": "2024-01-31"})
            self.assertEqual(res_me_empty.status_code, 200)
            self.assertContains(res_me_empty, "01/01/2024 – 31/01/2024")
            self.assertNotContains(res_me_empty, "0–0")

            # 2. Attendance management: full 20-row page matches 3-row query count + non-ISO dates + adjust context
            self.client.force_login(self.admin)
            with self.assertNumQueries(manage_few_query_count):
                res_m1 = self.client.get(manage_url)
            self.assertEqual(res_m1.status_code, 200)
            self.assertEqual(len(res_m1.context["records"]), 20)
            self.assertContains(
                res_m1,
                "Hiển thị <strong>1–20</strong> trong tổng số <strong>35</strong> bản ghi chấm công.",
            )

            # dd/mm/yyyy dates + employee filter + page 2 on attendance_manage
            res_mf2 = self.client.get(
                manage_url,
                {
                    "employee": str(self.sales_emp.pk),
                    "date_from": "01/12/2026",
                    "date_to": "24/12/2026",
                    "page": "2",
                },
            )
            self.assertEqual(res_mf2.status_code, 200)
            self.assertEqual(len(res_mf2.context["records"]), 4)
            self.assertContains(
                res_mf2,
                "Tìm thấy <strong>24</strong> bản ghi chấm công phù hợp (hiển thị 21–24).",
            )
            self.assertContains(
                res_mf2,
                f'href="?employee={self.sales_emp.pk}&amp;date_from=2026-12-01&amp;date_to=2026-12-24&amp;page=1"',
            )

            expected_return = (
                f"{manage_url}?employee={self.sales_emp.pk}&date_from=2026-12-01&date_to=2026-12-24&page=2"
            )
            top_adjust_href = (
                f"{adjust_url}?list_employee={self.sales_emp.pk}"
                "&list_date_from=2026-12-01&list_date_to=2026-12-24&list_page=2"
            )
            row_adjust_href = (
                f"{adjust_url}?employee={self.sales_emp.pk}&work_date=2026-12-01"
                f"&list_employee={self.sales_emp.pk}&list_date_from=2026-12-01&list_date_to=2026-12-24&list_page=2"
            )
            self.assertContains(res_mf2, f'href="{top_adjust_href.replace("&", "&amp;")}"')
            self.assertContains(res_mf2, f'href="{row_adjust_href.replace("&", "&amp;")}"')

            # "Bổ sung / điều chỉnh" does NOT prefill employee from list_employee, and Quay lại/Hủy return to filtered page 2
            res_top_adj = self.client.get(top_adjust_href)
            self.assertEqual(res_top_adj.status_code, 200)
            self.assertNotContains(res_top_adj, f'value="{self.sales_emp.pk}" selected')
            self.assertContains(res_top_adj, f'href="{expected_return.replace("&", "&amp;")}"', count=2)

            # "Điều chỉnh" prefills employee & work_date (as dd/mm/yyyy), and save returns to filtered page 2 with message naming code & dd/mm/yyyy
            res_row_adj = self.client.get(row_adjust_href)
            self.assertEqual(res_row_adj.status_code, 200)
            self.assertContains(res_row_adj, f'value="{self.sales_emp.pk}" selected')
            self.assertContains(res_row_adj, 'value="01/12/2026"')
            self.assertContains(res_row_adj, f'href="{expected_return.replace("&", "&amp;")}"', count=2)

            res_adj_save = self.client.post(
                row_adjust_href,
                {
                    "employee": str(self.sales_emp.pk),
                    "work_date": "2026-12-01",
                    "check_in": "08:10:00",
                    "check_out": "17:15:00",
                    "reason": "Điều chỉnh giờ chuẩn",
                },
                follow=True,
            )
            self.assertRedirects(res_adj_save, expected_return)
            self._assert_flash_message(
                res_adj_save,
                "success",
                f"Đã lưu chấm công cho nhân viên {self.sales_emp.code} ngày 01/12/2026 và ghi lịch sử điều chỉnh.",
            )

            # Prefill employee WITHOUT list_employee does NOT leak into back_url
            res_prefill_only = self.client.get(
                adjust_url,
                {"employee": str(self.sales_emp.pk), "work_date": "2026-12-01"},
            )
            self.assertContains(res_prefill_only, f'value="{self.sales_emp.pk}" selected')
            self.assertEqual(res_prefill_only.context["back_url"], manage_url)
            self.assertContains(res_prefill_only, f'href="{manage_url}"', count=3)

            # Unfiltered manage (only date filter) -> Điều chỉnh on row does NOT add employee to return URL
            res_date_only = self.client.get(
                manage_url, {"date_from": "2026-12-15", "date_to": "2026-12-15"}
            )
            row_date_only_href = (
                f"{adjust_url}?employee={self.inv_emp.pk}&work_date=2026-12-15"
                "&list_date_from=2026-12-15&list_date_to=2026-12-15"
            )
            self.assertContains(res_date_only, f'href="{row_date_only_href.replace("&", "&amp;")}"')
            res_adj_date_only = self.client.get(row_date_only_href)
            self.assertContains(
                res_adj_date_only,
                f'href="{manage_url}?date_from=2026-12-15&amp;date_to=2026-12-15"',
                count=2,
            )

            # Malformed return params on attendance_adjust are dropped and never cause 500 or open redirect
            res_mal = self.client.get(
                adjust_url,
                {
                    "next": "https://evil.example",
                    "list_employee": "١٢٣",
                    "list_date_from": "2026-12-20",
                    "list_date_to": "2026-12-10",
                    "list_page": "999999999999999",
                },
            )
            self.assertEqual(res_mal.status_code, 200)
            self.assertNotContains(res_mal, "evil.example")
            self.assertEqual(res_mal.context["back_url"], manage_url)
            self.assertContains(res_mal, f'href="{manage_url}"', count=3)

            # Invalid page params on both attendance pages never 500
            for bad_page in ("abc", "0", "-1", "999999999999999", "\x00", "١٢"):
                self.assertEqual(self.client.get(manage_url, {"page": bad_page}).status_code, 200)
                self.client.force_login(self.sales_user)
                self.assertEqual(self.client.get(me_url, {"page": bad_page}).status_code, 200)
                self.client.force_login(self.admin)

    def test_employee_and_attendance_audit_logs_are_readable_vietnamese(self):
        from django.urls import reverse
        from apps.common.models import AuditLog

        # 1. employee.update with changes uses Vietnamese labels, dd/mm/yyyy, "(trống)", arrow
        target = emp(40, full_name="Lê Audit", hire_date=date(2025, 1, 1))
        services.update_employee(
            self.admin,
            target,
            {
                "full_name": "Lê Audit",
                "phone": target.phone,
                "hire_date": date(2025, 2, 15),
                "citizen_id": "012345678901",
                "email": "a@b.vn",
                "address": "",
            },
        )
        upd_log = AuditLog.objects.filter(
            action="employee.update", target=f"employee:{target.pk}"
        ).first()
        self.assertIsNotNone(upd_log)
        self.assertIn("Ngày vào làm: 01/01/2025 → 15/02/2025", upd_log.detail)
        self.assertIn("Email: (trống) → a@b.vn", upd_log.detail)
        self.assertIn("CCCD: (trống) → 012345678901", upd_log.detail)
        for forbidden in ("hire_date", "citizen_id", "datetime.date", "None", "'"):
            self.assertNotIn(forbidden, upd_log.detail)

        # 2. employee.update with no changes logs "Không có thay đổi" (never empty)
        before_count = AuditLog.objects.filter(
            action="employee.update", target=f"employee:{target.pk}"
        ).count()
        services.update_employee(
            self.admin,
            target,
            {
                "full_name": "Lê Audit",
                "phone": target.phone,
                "hire_date": date(2025, 2, 15),
                "citizen_id": "012345678901",
                "email": "a@b.vn",
                "address": "",
            },
        )
        self.assertEqual(
            AuditLog.objects.filter(
                action="employee.update", target=f"employee:{target.pk}"
            ).count(),
            before_count + 1,
        )
        noop_log = AuditLog.objects.filter(
            action="employee.update", target=f"employee:{target.pk}"
        ).first()
        self.assertEqual(noop_log.detail, "Không có thay đổi")

        # 3. employee.stop prints dd/mm/yyyy
        services.stop_employee(self.admin, target, "Nghỉ hưu", date(2025, 6, 5))
        stop_log = AuditLog.objects.filter(
            action="employee.stop", target=f"employee:{target.pk}"
        ).first()
        self.assertIn("05/06/2025", stop_log.detail)
        self.assertNotIn("2025-06-05", stop_log.detail)

        # 4. Detail page renders these readable Vietnamese logs
        self.client.force_login(self.admin)
        detail_res = self.client.get(reverse("staff:employee_detail", kwargs={"pk": target.pk}))
        self.assertContains(detail_res, "Ngày vào làm: 01/01/2025 → 15/02/2025")
        self.assertContains(detail_res, "Không có thay đổi")
        self.assertContains(detail_res, "05/06/2025")

        # 5. attendance.adjust uses dd/mm/yyyy and "(trống)" instead of None
        att = services.adjust_attendance(
            self.admin,
            self.sales_emp,
            date(2025, 4, 9),
            time(8, 0, 0),
            time(17, 0, 0),
            "Bổ sung mới",
        )
        adj_log = AuditLog.objects.filter(
            action="attendance.adjust", target=f"attendance:{att.pk}"
        ).first()
        self.assertIn("09/04/2025", adj_log.detail)
        self.assertIn("(trống)", adj_log.detail)
        self.assertNotIn("None", adj_log.detail)
        self.assertNotIn("2025-04-09", adj_log.detail)

    def test_staff_date_and_time_inputs_use_locale_independent_dmy_and_24h_formats(self):
        from django.urls import reverse

        expected_date_error = (
            "Vui lòng nhập ngày theo dạng ngày/tháng/năm, ví dụ 25/12/2026."
        )
        expected_time_error = (
            "Định dạng giờ không hợp lệ. Vui lòng nhập theo HH:MM hoặc HH:MM:SS "
            "(24 giờ, ví dụ 17:00 hoặc 08:01:10)."
        )

        self.client.force_login(self.admin)

        # Every staff date input uses data-date-picker="dmy" text input, never type="date".
        date_pages = [
            (reverse("staff:employee_create"), 1),
            (reverse("staff:employee_edit", kwargs={"pk": self.sales_emp.pk}), 1),
            (reverse("staff:employee_detail", kwargs={"pk": self.sales_emp.pk}), 1),
            (reverse("staff:attendance_manage"), 2),
            (reverse("staff:attendance_adjust"), 1),
        ]
        for url, expected_count in date_pages:
            with self.subTest(page=url):
                res = self.client.get(url)
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, 'data-date-picker="dmy"', count=expected_count)
                self.assertNotContains(res, 'type="date"')
                self.assertNotContains(res, 'type="time"')

        self.client.force_login(self.sales_user)
        res_me = self.client.get(reverse("staff:attendance_me"))
        self.assertContains(res_me, 'data-date-picker="dmy"', count=2)
        self.assertNotContains(res_me, 'type="date"')

        # Employee create & edit accept dd/mm/yyyy and ISO, prefill dd/mm/yyyy, reject invalid dates.
        self.client.force_login(self.admin)
        create_url = reverse("staff:employee_create")
        res_created = self.client.post(
            create_url,
            {
                "full_name": "Ngô Ngày Tháng",
                "phone": "0909000011",
                "hire_date": "27/12/2026",
            },
        )
        created_emp = Employee.objects.get(phone="0909000011")
        self.assertRedirects(
            res_created, reverse("staff:employee_detail", kwargs={"pk": created_emp.pk})
        )
        self.assertEqual(created_emp.hire_date, date(2026, 12, 27))

        edit_url = reverse("staff:employee_edit", kwargs={"pk": created_emp.pk})
        res_edit_get = self.client.get(edit_url)
        self.assertContains(res_edit_get, 'value="27/12/2026"')

        for bad_date in ("31/02/2026", "2026-02-30", "abc"):
            with self.subTest(target="employee_create", bad_date=bad_date):
                res_bad = self.client.post(
                    create_url,
                    {
                        "full_name": "Ngô Lỗi Ngày",
                        "phone": "0909000012",
                        "hire_date": bad_date,
                    },
                )
                self.assertEqual(res_bad.status_code, 200)
                self.assertEqual(
                    res_bad.context["form"].errors["hire_date"],
                    [expected_date_error],
                )
                self.assertContains(res_bad, f'value="{bad_date}"')

        # Stop form accepts dd/mm/yyyy and rejects invalid dates cleanly.
        stop_url = reverse("staff:employee_stop", kwargs={"pk": created_emp.pk})
        for bad_date in ("31/02/2026", "2026-02-30", "abc"):
            with self.subTest(target="employee_stop", bad_date=bad_date):
                res_bad = self.client.post(
                    stop_url, {"reason": "Nghỉ", "stop_date": bad_date}
                )
                self.assertEqual(res_bad.status_code, 200)
                self.assertEqual(
                    res_bad.context["stop_form"].errors["stop_date"],
                    [expected_date_error],
                )
                self.assertContains(res_bad, f'value="{bad_date}"')

        res_stop_ok = self.client.post(
            stop_url, {"reason": "Nghỉ theo kế hoạch", "stop_date": "31/12/2026"}
        )
        self.assertRedirects(
            res_stop_ok, reverse("staff:employee_detail", kwargs={"pk": created_emp.pk})
        )
        created_emp.refresh_from_db()
        self.assertEqual(created_emp.stop_date, date(2026, 12, 31))

        # Attendance filters accept dd/mm/yyyy & ISO, display dd/mm/yyyy when loaded from ISO links,
        # and return one Vietnamese dd/mm/yyyy error for invalid dates.
        manage_url = reverse("staff:attendance_manage")
        res_iso_display = self.client.get(
            manage_url, {"date_from": "2026-12-01", "date_to": "2026-12-27"}
        )
        self.assertEqual(res_iso_display.status_code, 200)
        self.assertContains(res_iso_display, 'value="01/12/2026"')
        self.assertContains(res_iso_display, 'value="27/12/2026"')

        for bad_date in ("31/02/2026", "2026-02-30", "abc"):
            with self.subTest(target="attendance_manage", bad_date=bad_date):
                res_bad = self.client.get(manage_url, {"date_from": bad_date})
                self.assertEqual(res_bad.status_code, 200)
                self.assertEqual(
                    res_bad.context["form"].errors["date_from"],
                    [expected_date_error],
                )
                self.assertContains(res_bad, f'value="{bad_date}"')

        # Attendance adjust: dd/mm/yyyy date + 24-hour times keeping seconds & accepting HH:MM.
        adjust_url = reverse("staff:attendance_adjust")
        att = Attendance.objects.create(
            employee=self.sales_emp,
            work_date=date(2025, 5, 10),
            check_in=time(8, 1, 10),
            check_out=time(17, 0, 0),
        )
        res_prefill = self.client.get(
            adjust_url,
            {"employee": str(self.sales_emp.pk), "work_date": "10/05/2025"},
        )
        self.assertEqual(res_prefill.status_code, 200)
        self.assertContains(res_prefill, 'value="10/05/2025"')
        self.assertContains(res_prefill, 'value="08:01:10"')
        self.assertContains(res_prefill, 'value="17:00:00"')
        self.assertNotContains(res_prefill, "PM")

        # Unchanged check_in ("08:01:10") + HH:MM check_out ("17:30") saves cleanly.
        res_save = self.client.post(
            adjust_url,
            {
                "employee": str(self.sales_emp.pk),
                "work_date": "10/05/2025",
                "check_in": "08:01:10",
                "check_out": "17:30",
                "reason": "Điều chỉnh giờ ra",
            },
        )
        self.assertRedirects(res_save, manage_url)
        att.refresh_from_db()
        self.assertEqual(att.check_in, time(8, 1, 10))
        self.assertEqual(att.check_out, time(17, 30, 0))

        # Invalid times & dates show Vietnamese field errors naming the format and keep typed text.
        for bad_time in ("25:00", "abc", "05:00 PM"):
            with self.subTest(target="attendance_adjust_time", bad_time=bad_time):
                res_bad_t = self.client.post(
                    adjust_url,
                    {
                        "employee": str(self.sales_emp.pk),
                        "work_date": "10/05/2025",
                        "check_in": bad_time,
                        "check_out": "17:00",
                        "reason": "Thử lỗi giờ",
                    },
                )
                self.assertEqual(res_bad_t.status_code, 200)
                self.assertEqual(
                    res_bad_t.context["form"].errors["check_in"],
                    [expected_time_error],
                )
                self.assertContains(res_bad_t, f'value="{bad_time}"')
                self.assertContains(res_bad_t, 'id="id_check_in_error"')

    def test_employee_create_and_edit_report_all_field_errors_and_duplicates_at_once(self):
        from django.urls import reverse

        self.client.force_login(self.admin)
        self.admin_emp.citizen_id = "079090000111"
        self.admin_emp.save(update_fields=["citizen_id"])
        self.sales_emp.citizen_id = "079090000222"
        self.sales_emp.save(update_fields=["citizen_id"])
        self.inv_emp.citizen_id = "079090000333"
        self.inv_emp.save(update_fields=["citizen_id"])

        create_url = reverse("staff:employee_create")
        edit_url = reverse("staff:employee_edit", kwargs={"pk": self.sales_emp.pk})

        # 1. Invalid phone, citizen_id, email -> all three field errors in one response on create & edit.
        for label, url in (("create", create_url), ("edit", edit_url)):
            with self.subTest(form_mode=label, case="three_invalid_fields"):
                res = self.client.post(
                    url,
                    {
                        "full_name": "Nguyễn Kiểm Tra",
                        "phone": "12",
                        "hire_date": "27/12/2026",
                        "citizen_id": "12",
                        "email": "abc",
                        "address": "123 Đường Test",
                    },
                )
                self.assertEqual(res.status_code, 200)
                form = res.context["form"]
                self.assertEqual(form.non_field_errors(), [])
                self.assertEqual(
                    form.errors["phone"],
                    ["SĐT phải gồm 10 chữ số và bắt đầu bằng 0."],
                )
                self.assertEqual(
                    form.errors["citizen_id"],
                    ["CCCD phải gồm 12 chữ số."],
                )
                self.assertEqual(form.errors["email"], ["Vui lòng nhập đúng địa chỉ email, ví dụ ten@example.com."])
                self.assertContains(res, "Vui lòng kiểm tra 3 mục bên dưới")
                self.assertContains(res, 'href="#id_phone"')
                self.assertContains(res, 'href="#id_citizen_id"')
                self.assertContains(res, 'href="#id_email"')
                self.assertContains(res, 'id="id_phone_error"')
                self.assertContains(res, 'id="id_citizen_id_error"')
                self.assertContains(res, 'id="id_email_error"')
                # Typed values preserved.
                self.assertContains(res, 'value="12"', count=2)
                self.assertContains(res, 'value="abc"')
                self.assertContains(res, 'value="27/12/2026"')
                self.assertContains(res, 'value="123 Đường Test"')

        # 2. Simultaneous duplicate phone + duplicate citizen_id -> both reported at their own fields.
        for label, url in (("create", create_url), ("edit", edit_url)):
            with self.subTest(form_mode=label, case="both_duplicates"):
                res_dup = self.client.post(
                    url,
                    {
                        "full_name": "Nguyễn Trùng Kép",
                        "phone": self.admin_emp.phone,
                        "hire_date": "27/12/2026",
                        "citizen_id": self.inv_emp.citizen_id,
                        "email": "valid@nhasach.vn",
                    },
                )
                self.assertEqual(res_dup.status_code, 200)
                form_dup = res_dup.context["form"]
                self.assertEqual(form_dup.non_field_errors(), [])
                self.assertEqual(
                    form_dup.errors["phone"], ["SĐT đã thuộc về nhân viên khác."]
                )
                self.assertEqual(
                    form_dup.errors["citizen_id"], ["CCCD đã thuộc về nhân viên khác."]
                )
                self.assertContains(res_dup, "Vui lòng kiểm tra 2 mục bên dưới")
                self.assertContains(res_dup, 'href="#id_phone"')
                self.assertContains(res_dup, 'href="#id_citizen_id"')

        # 3. On edit, keeping the employee's own phone & citizen_id is not a duplicate.
        res_own = self.client.post(
            edit_url,
            {
                "full_name": "Trần Bán Hàng Cập Nhật",
                "phone": self.sales_emp.phone,
                "hire_date": "05/01/2025",
                "citizen_id": self.sales_emp.citizen_id,
                "email": "sales.updated@nhasach.vn",
                "address": "Quận 1",
            },
        )
        self.assertRedirects(
            res_own, reverse("staff:employee_detail", kwargs={"pk": self.sales_emp.pk})
        )
        self.sales_emp.refresh_from_db()
        self.assertEqual(self.sales_emp.full_name, "Trần Bán Hàng Cập Nhật")
        self.assertEqual(self.sales_emp.email, "sales.updated@nhasach.vn")

        # 4. Direct service calls still reject invalid and duplicate data with BusinessError.
        with self.assertRaisesMessage(BusinessError, "Vui lòng nhập đủ"):
            services.create_employee(
                self.admin, {"full_name": "", "phone": "0901234567", "hire_date": date(2026, 1, 1)}
            )
        with self.assertRaisesMessage(BusinessError, "SĐT phải gồm 10 chữ số"):
            services.create_employee(
                self.admin,
                {
                    "full_name": "Direct Bad",
                    "phone": "12",
                    "citizen_id": "12",
                    "email": "abc",
                    "hire_date": date(2026, 1, 1),
                },
            )
        with self.assertRaisesMessage(BusinessError, "Vui lòng nhập đúng địa chỉ email, ví dụ ten@example.com."):
            services.update_employee(
                self.admin,
                self.sales_emp,
                {
                    "full_name": self.sales_emp.full_name,
                    "phone": self.sales_emp.phone,
                    "citizen_id": self.sales_emp.citizen_id,
                    "email": "abc",
                    "hire_date": self.sales_emp.hire_date,
                },
            )
        with self.assertRaisesMessage(BusinessError, "CCCD đã thuộc về nhân viên khác."):
            services.update_employee(
                self.admin,
                self.sales_emp,
                {
                    "full_name": self.sales_emp.full_name,
                    "phone": self.sales_emp.phone,
                    "citizen_id": self.admin_emp.citizen_id,
                    "email": "",
                    "hire_date": self.sales_emp.hire_date,
                },
            )





