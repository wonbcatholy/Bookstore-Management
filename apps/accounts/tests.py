"""Tests for role constants, group data migration, and seed_demo_users command."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from apps.accounts.roles import (
    ADMIN,
    ALL_ROLES,
    INVENTORY,
    ROLE_LABELS,
    SALES,
    get_role_labels,
    get_user_roles,
)

User = get_user_model()


class RoleMigrationAndHelperTests(TestCase):
    def test_role_groups_exist_after_migrations(self):
        existing = set(Group.objects.values_list("name", flat=True))
        self.assertTrue({ADMIN, SALES, INVENTORY}.issubset(existing))

    def test_migration_does_not_create_users(self):
        self.assertEqual(User.objects.count(), 0)

    def test_role_labels_vietnamese(self):
        self.assertEqual(ROLE_LABELS[ADMIN], "Quản trị viên")
        self.assertEqual(ROLE_LABELS[SALES], "Nhân viên bán hàng")
        self.assertEqual(ROLE_LABELS[INVENTORY], "Nhân viên kho")

    def test_get_user_roles_for_anonymous_and_none(self):
        self.assertEqual(get_user_roles(None), set())
        self.assertEqual(get_user_roles(AnonymousUser()), set())

    def test_get_user_roles_ignores_unrelated_groups(self):
        user = User.objects.create_user(username="guest", password="Password@123")
        other_group = Group.objects.create(name="Unrelated Group")
        user.groups.add(other_group)
        self.assertEqual(get_user_roles(user), set())

    def test_get_user_roles_single_and_multiple_roles(self):
        user = User.objects.create_user(username="staff1", password="Password@123")
        sales_group = Group.objects.get(name=SALES)
        inv_group = Group.objects.get(name=INVENTORY)
        user.groups.add(sales_group)
        self.assertEqual(get_user_roles(user), {SALES})

        user.groups.add(inv_group)
        self.assertEqual(get_user_roles(user), {SALES, INVENTORY})

    def test_get_user_roles_superuser_without_group_includes_admin(self):
        superuser = User.objects.create_superuser(
            username="root_user",
            email="root@example.com",
            password="Password@123",
        )
        self.assertEqual(superuser.groups.count(), 0)
        self.assertEqual(get_user_roles(superuser), {ADMIN})

    def test_get_user_roles_superuser_keeps_additional_group_roles(self):
        superuser = User.objects.create_superuser(
            username="root_sales",
            email="rootsales@example.com",
            password="Password@123",
        )
        superuser.groups.add(Group.objects.get(name=SALES))
        self.assertEqual(get_user_roles(superuser), {ADMIN, SALES})

    def test_get_role_labels_preserves_canonical_order(self):
        labels = get_role_labels({INVENTORY, ADMIN})
        self.assertEqual(labels, ["Quản trị viên", "Nhân viên kho"])


class SeedDemoUsersCommandTests(TestCase):
    @override_settings(DEBUG=False)
    def test_refuses_when_debug_is_false(self):
        with self.assertRaises(CommandError) as ctx:
            call_command("seed_demo_users", stdout=StringIO())
        self.assertIn("DEBUG", str(ctx.exception))
        self.assertEqual(User.objects.count(), 0)

    @override_settings(DEBUG=True)
    def test_creates_three_demo_users_with_expected_groups_and_flags(self):
        out = StringIO()
        call_command("seed_demo_users", stdout=out)

        expected = {
            "admin_demo": ADMIN,
            "sales_demo": SALES,
            "inventory_demo": INVENTORY,
        }
        self.assertEqual(User.objects.count(), 3)
        for username, role_name in expected.items():
            user = User.objects.get(username=username)
            self.assertTrue(user.check_password("Demo@12345"))
            self.assertFalse(user.is_staff)
            self.assertFalse(user.is_superuser)
            self.assertEqual(list(user.groups.values_list("name", flat=True)), [role_name])

        output = out.getvalue()
        self.assertIn("3 created", output)
        self.assertIn("0 already existed", output)

    @override_settings(DEBUG=True)
    def test_custom_password_flag(self):
        call_command("seed_demo_users", password="CustomPass@99", stdout=StringIO())
        user = User.objects.get(username="sales_demo")
        self.assertTrue(user.check_password("CustomPass@99"))

    @override_settings(DEBUG=True)
    def test_empty_password_raises_command_error(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo_users", password="", stdout=StringIO())

    @override_settings(DEBUG=True)
    def test_idempotent_and_does_not_overwrite_password_without_reset_flag(self):
        call_command("seed_demo_users", stdout=StringIO())

        sales_user = User.objects.get(username="sales_demo")
        sales_user.set_password("KeepMyPassword@1")
        sales_user.save()

        out = StringIO()
        call_command("seed_demo_users", password="OtherPassword@2", stdout=out)

        self.assertEqual(User.objects.count(), 3)
        sales_user.refresh_from_db()
        self.assertTrue(sales_user.check_password("KeepMyPassword@1"))
        self.assertFalse(sales_user.check_password("OtherPassword@2"))
        self.assertIn("0 created", out.getvalue())
        self.assertIn("3 already existed", out.getvalue())

    @override_settings(DEBUG=True)
    def test_reattaches_missing_group_on_existing_demo_user(self):
        call_command("seed_demo_users", stdout=StringIO())
        inv_user = User.objects.get(username="inventory_demo")
        inv_user.set_password("KeepInv@123")
        inv_user.save()
        inv_user.groups.clear()

        call_command("seed_demo_users", stdout=StringIO())

        inv_user.refresh_from_db()
        self.assertTrue(inv_user.groups.filter(name=INVENTORY).exists())
        self.assertTrue(inv_user.check_password("KeepInv@123"))

    @override_settings(DEBUG=True)
    def test_reset_password_updates_existing_demo_users(self):
        call_command("seed_demo_users", stdout=StringIO())
        call_command(
            "seed_demo_users",
            password="ResetPass@2026",
            reset_password=True,
            stdout=StringIO(),
        )
        for username in ("admin_demo", "sales_demo", "inventory_demo"):
            user = User.objects.get(username=username)
            self.assertTrue(user.check_password("ResetPass@2026"))

    @override_settings(DEBUG=True)
    def test_does_not_touch_preexisting_admin_superuser(self):
        existing_admin = User.objects.create_superuser(
            username="admin",
            email="admin@bookstore.local",
            password="SuperSecret@Admin1",
        )

        call_command(
            "seed_demo_users",
            password="DemoChanged@999",
            reset_password=True,
            stdout=StringIO(),
        )

        existing_admin.refresh_from_db()
        self.assertTrue(existing_admin.check_password("SuperSecret@Admin1"))
        self.assertEqual(existing_admin.email, "admin@bookstore.local")
        self.assertTrue(existing_admin.is_superuser)
        self.assertTrue(existing_admin.is_staff)
        self.assertEqual(existing_admin.groups.count(), 0)
        self.assertEqual(User.objects.count(), 4)

    @override_settings(DEBUG=True)
    def test_ensures_groups_exist_if_missing(self):
        Group.objects.filter(name__in=ALL_ROLES).delete()
        call_command("seed_demo_users", stdout=StringIO())
        for role_name in ALL_ROLES:
            self.assertTrue(Group.objects.filter(name=role_name).exists())

    @override_settings(DEBUG=True)
    def test_refuses_existing_superuser_demo_account_without_partial_changes(self):
        priv_user = User.objects.create_superuser(
            username="admin_demo",
            email="priv@example.com",
            password="PrivSuper@Password1",
        )

        for reset_flag in (True, False):
            with self.subTest(reset_password=reset_flag):
                with self.assertRaises(CommandError) as ctx:
                    call_command(
                        "seed_demo_users",
                        password="DemoChanged@999",
                        reset_password=reset_flag,
                        stdout=StringIO(),
                    )
                self.assertIn("admin_demo", str(ctx.exception))

                priv_user.refresh_from_db()
                self.assertTrue(priv_user.check_password("PrivSuper@Password1"))
                self.assertEqual(priv_user.groups.count(), 0)
                self.assertTrue(priv_user.is_superuser)
                self.assertEqual(User.objects.count(), 1)
                self.assertFalse(User.objects.filter(username="sales_demo").exists())
                self.assertFalse(User.objects.filter(username="inventory_demo").exists())

    @override_settings(DEBUG=True)
    def test_refuses_existing_staff_demo_account_without_partial_changes(self):
        existing_regular = User.objects.create_user(
            username="admin_demo",
            password="KeepRegular@Password1",
            is_staff=False,
            is_superuser=False,
        )
        staff_user = User.objects.create_user(
            username="sales_demo",
            password="StaffSecret@Password1",
            is_staff=True,
            is_superuser=False,
        )

        with self.assertRaises(CommandError) as ctx:
            call_command(
                "seed_demo_users",
                password="DemoChanged@999",
                reset_password=True,
                stdout=StringIO(),
            )
        self.assertIn("sales_demo", str(ctx.exception))

        staff_user.refresh_from_db()
        self.assertTrue(staff_user.check_password("StaffSecret@Password1"))
        self.assertEqual(staff_user.groups.count(), 0)
        self.assertTrue(staff_user.is_staff)
        self.assertFalse(staff_user.is_superuser)

        existing_regular.refresh_from_db()
        self.assertTrue(existing_regular.check_password("KeepRegular@Password1"))
        self.assertEqual(existing_regular.groups.count(), 0)

        self.assertEqual(User.objects.count(), 2)
        self.assertFalse(User.objects.filter(username="inventory_demo").exists())


class AccountViewsTests(TestCase):
    PASSWORD = "StrongPassword@123"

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
        from datetime import date
        from apps.staff.models import Employee

        self.admin_user = self._make_user("admin_user", "admin@example.test", roles=(ADMIN,))
        self.sales_user = self._make_user("sales_user", "sales@example.test", roles=(SALES,))
        self.inv_user = self._make_user("inv_user", "inv@example.test", roles=(INVENTORY,))
        self.no_role_user = self._make_user("norole_user", "norole@example.test", roles=())
        self.locked_user = self._make_user(
            "locked_user", "locked@example.test", roles=(SALES,), is_active=False
        )
        self.superuser = User.objects.create_superuser(
            username="root_admin",
            email="root@example.test",
            password=self.PASSWORD,
        )

        self.sales_emp = Employee.objects.create(
            full_name="Nguyễn Bán Hàng",
            phone="0901000001",
            hire_date=date(2025, 1, 10),
            user=self.sales_user,
        )
        self.free_emp = Employee.objects.create(
            full_name="Trần Chưa Có TK",
            phone="0901000002",
            hire_date=date(2025, 2, 1),
        )

    def _make_user(self, username, email, roles=(), is_active=True):
        user = User.objects.create_user(
            username=username,
            email=email,
            password=self.PASSWORD,
            is_active=is_active,
        )
        for role_name in roles:
            user.groups.add(Group.objects.get(name=role_name))
        return user

    def test_anonymous_redirected_to_login_for_account_routes(self):
        from django.urls import reverse

        urls = [
            reverse("accounts:user_list"),
            reverse("accounts:user_create"),
            reverse("accounts:user_edit", kwargs={"pk": self.sales_user.pk}),
            reverse("accounts:role_list"),
            reverse("accounts:role_permissions", kwargs={"role_name": ADMIN}),
        ]
        login_url = reverse("login")
        for url in urls:
            with self.subTest(url=url):
                res = self.client.get(url)
                self.assertRedirects(res, f"{login_url}?next={url}", fetch_redirect_response=False)

    def test_forbidden_roles_receive_403(self):
        from django.urls import reverse

        get_urls = [
            reverse("accounts:user_list"),
            reverse("accounts:user_create"),
            reverse("accounts:user_edit", kwargs={"pk": self.sales_user.pk}),
            reverse("accounts:role_list"),
            reverse("accounts:role_permissions", kwargs={"role_name": ADMIN}),
        ]
        for forbidden_user in (self.sales_user, self.inv_user, self.no_role_user):
            self.client.force_login(forbidden_user)
            for url in get_urls:
                with self.subTest(user=forbidden_user.username, url=url):
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, 403)

            for post_url in (
                reverse("accounts:user_lock", kwargs={"pk": self.inv_user.pk}),
                reverse("accounts:user_unlock", kwargs={"pk": self.locked_user.pk}),
            ):
                with self.subTest(user=forbidden_user.username, post_url=post_url):
                    res = self.client.post(post_url, {"reason": "test"})
                    self.assertEqual(res.status_code, 403)

    def test_user_list_renders_users_roles_status_and_lock_controls(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        res = self.client.get(reverse("accounts:user_list"))
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(res, "accounts/user_list.html")
        self.assertContains(res, "<title>Tài khoản | Quản lý Nhà sách</title>", html=True)
        self.assertContains(res, "Tạo tài khoản")
        self.assertContains(res, reverse("accounts:user_create"))

        # Linked employee, superuser without employee, Vietnamese roles, statuses
        self.assertContains(res, self.sales_emp.full_name)
        self.assertContains(res, self.sales_emp.code)
        self.assertContains(res, reverse("staff:employee_detail", kwargs={"pk": self.sales_emp.pk}))
        self.assertContains(res, "root_admin")
        self.assertContains(res, "Quản trị viên")
        self.assertContains(res, "Nhân viên bán hàng")
        self.assertContains(res, "Nhân viên kho")
        self.assertContains(res, "Đang hoạt động")
        self.assertContains(res, "Đã khóa")

        # Own row must NOT have lock control
        self.assertNotContains(res, reverse("accounts:user_lock", kwargs={"pk": self.admin_user.pk}))

        # Another active user has inline <details> lock form with required reason & label + own CSRF
        sales_lock_url = reverse("accounts:user_lock", kwargs={"pk": self.sales_user.pk})
        self.assertContains(res, "<details")
        self.assertContains(res, f'for="lock-reason-{self.sales_user.pk}"')
        self.assertContains(res, f'id="lock-reason-{self.sales_user.pk}"')
        lock_forms = self._assert_post_form_has_csrf(res, sales_lock_url)
        reason_inputs = [
            inp for inp in lock_forms[0]["inputs"]
            if inp.get("name") == "reason" and "required" in inp
        ]
        self.assertEqual(len(reason_inputs), 1)

        # Locked user has unlock POST form with its own CSRF and no lock form
        locked_unlock_url = reverse("accounts:user_unlock", kwargs={"pk": self.locked_user.pk})
        locked_lock_url = reverse("accounts:user_lock", kwargs={"pk": self.locked_user.pk})
        self._assert_post_form_has_csrf(res, locked_unlock_url)
        self.assertContains(res, "Mở khóa")
        self.assertNotContains(res, f'action="{locked_lock_url}"')

        # Compact table + wrapping cells + stacked open disclosure layout prevent desktop clipping
        from django.conf import settings
        self.assertContains(res, "data-table--compact")
        self.assertContains(res, "user-table")
        self.assertContains(res, "user-table__account")
        self.assertContains(res, "user-table__username")
        self.assertContains(res, "user-table__email")
        self.assertContains(res, "user-table__employee")
        self.assertContains(res, "user-table__actions")
        modules_css = (settings.BASE_DIR / "static" / "css" / "modules.css").read_text(encoding="utf-8")
        self.assertIn(".table-action-group:has(.inline-disclosure[open])", modules_css)
        self.assertIn(".inline-disclosure[open]", modules_css)

        # Edit links exist
        self.assertContains(res, reverse("accounts:user_edit", kwargs={"pk": self.sales_user.pk}))

        # No .sr-only inside table-responsive, no CN-02 code
        self.assertNotContains(res, "CN-02")
        self.assertNotContains(res, "CN02")
        self.assertNotContains(res, "sr-only")

    def test_user_list_search_keeps_query_shows_clear_and_empty_state(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        url = reverse("accounts:user_list")

        res_unfiltered = self.client.get(url)
        self.assertNotContains(res_unfiltered, "Xóa bộ lọc")

        res_filtered = self.client.get(url, {"q": "sales@example.test"})
        self.assertEqual(res_filtered.status_code, 200)
        self.assertContains(res_filtered, 'value="sales@example.test"')
        self.assertContains(res_filtered, "Xóa bộ lọc")
        self.assertContains(res_filtered, "sales_user")
        self.assertNotContains(res_filtered, "inv_user")

        res_empty = self.client.get(url, {"q": "<script>alert(1)</script>"})
        self.assertEqual(res_empty.status_code, 200)
        self.assertContains(res_empty, "Không tìm thấy tài khoản phù hợp")
        self.assertNotContains(res_empty, "<script>alert(1)</script>")
        self.assertContains(res_empty, "&lt;script&gt;alert(1)&lt;/script&gt;")

    def test_user_create_renders_vietnamese_choices_and_never_echoes_password(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        url = reverse("accounts:user_create")

        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(res, "accounts/form.html")
        self.assertContains(res, "<title>Tạo tài khoản | Quản lý Nhà sách</title>", html=True)
        self.assertContains(res, f'href="{reverse("accounts:user_list")}"')
        self.assertContains(res, '<option value="Admin">Quản trị viên</option>', html=True)
        self.assertContains(res, '<option value="Sales Staff">Nhân viên bán hàng</option>', html=True)
        self.assertContains(res, '<option value="Inventory Staff">Nhân viên kho</option>', html=True)

        secret_pw = "DoNotEchoThisPass@999"
        res_fail = self.client.post(
            url,
            {
                "username": self.sales_user.username,  # duplicate username triggers error
                "email": "fresh@example.test",
                "password": secret_pw,
                "employee": str(self.free_emp.pk),
                "role": SALES,
            },
        )
        self.assertEqual(res_fail.status_code, 200)
        self.assertContains(res_fail, "Tên đăng nhập đã tồn tại.")
        self.assertNotContains(res_fail, secret_pw)

    def test_user_edit_renders_roles_checkbox_group_and_shows_group_errors(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        edit_url = reverse("accounts:user_edit", kwargs={"pk": self.sales_user.pk})

        res = self.client.get(edit_url)
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(res, "accounts/form.html")
        self.assertContains(res, "<fieldset")
        self.assertContains(res, "<legend")
        self.assertContains(res, "Vai trò")
        self.assertContains(res, 'for="id_roles_0"')
        self.assertContains(res, "Quản trị viên")
        self.assertContains(res, "Nhân viên bán hàng")
        self.assertContains(res, "Nhân viên kho")
        self.assertContains(res, 'value="Sales Staff"')
        self.assertContains(res, f'href="{reverse("accounts:user_list")}"')

        # Failed submit with empty roles shows error on roles group
        res_empty_roles = self.client.post(edit_url, {"email": "sales@example.test"})
        self.assertEqual(res_empty_roles.status_code, 200)
        self.assertContains(res_empty_roles, 'id="id_roles_error"')
        self.assertContains(res_empty_roles, 'role="alert"')

        # Failed submit when admin tries to change their own roles shows roles error
        self_edit_url = reverse("accounts:user_edit", kwargs={"pk": self.admin_user.pk})
        res_self = self.client.post(
            self_edit_url,
            {"email": self.admin_user.email, "roles": [SALES]},
        )
        self.assertEqual(res_self.status_code, 200)
        self.assertContains(res_self, 'id="id_roles_error"')
        self.assertContains(res_self, "Bạn không thể tự thay đổi vai trò của chính mình.")

    def test_role_list_renders_vietnamese_names_counts_and_empty_state(self):
        from django.urls import reverse

        self.client.force_login(self.superuser)
        url = reverse("accounts:role_list")

        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(res, "accounts/role_list.html")
        self.assertContains(res, "<title>Vai trò và phân quyền | Quản lý Nhà sách</title>", html=True)
        self.assertContains(res, "Quản trị viên")
        self.assertContains(res, "Nhân viên bán hàng")
        self.assertContains(res, "Nhân viên kho")
        for role_name in ALL_ROLES:
            self.assertContains(
                res, reverse("accounts:role_permissions", kwargs={"role_name": role_name})
            )
        # Sales Staff has 2 users (sales_user + locked_user)
        self.assertContains(
            res,
            '<td role="cell" class="list-table__num" data-label="Số tài khoản">2</td>',
            html=True,
        )
        self.assertNotContains(res, "CN-03")
        self.assertNotContains(res, "CN03")

        # Empty state when role groups are absent
        Group.objects.filter(name__in=ALL_ROLES).delete()
        res_empty = self.client.get(url)
        self.assertEqual(res_empty.status_code, 200)
        self.assertContains(res_empty, "Chưa có vai trò nào trong hệ thống.")

    def test_role_permissions_renders_vietnamese_descriptions_and_unknown_code_fallback(self):
        from unittest.mock import patch
        from django.urls import reverse
        from apps.accounts.permissions import ROLE_PERMISSIONS

        self.client.force_login(self.admin_user)
        for role_name, label in ROLE_LABELS.items():
            url = reverse("accounts:role_permissions", kwargs={"role_name": role_name})
            with self.subTest(role=role_name):
                res = self.client.get(url)
                self.assertEqual(res.status_code, 200)
                self.assertTemplateUsed(res, "accounts/role_permissions.html")
                self.assertContains(res, label)
                self.assertContains(res, "Chỉ xem")
                self.assertContains(res, reverse("accounts:role_list"))
                for raw_code in ("CN01", "CN02", "CN03", "CN04", "CN05_SELF", "CN05_MANAGE"):
                    self.assertNotContains(res, raw_code)

        # Unknown permission code still renders gracefully without failing
        with patch.dict(ROLE_PERMISSIONS, {SALES: {"CN01", "UNKNOWN_FUTURE_CODE"}}):
            res_unknown = self.client.get(
                reverse("accounts:role_permissions", kwargs={"role_name": SALES})
            )
            self.assertEqual(res_unknown.status_code, 200)
            self.assertContains(res_unknown, "Đăng nhập và đăng xuất")
            self.assertContains(res_unknown, "UNKNOWN_FUTURE_CODE")

        # Empty permissions set renders empty state
        with patch.dict(ROLE_PERMISSIONS, {SALES: set()}):
            res_empty = self.client.get(
                reverse("accounts:role_permissions", kwargs={"role_name": SALES})
            )
            self.assertEqual(res_empty.status_code, 200)
            self.assertContains(res_empty, "Vai trò này chưa có quyền nào được gán.")

        # Unknown role name returns 403
        res_bad_role = self.client.get(
            reverse("accounts:role_permissions", kwargs={"role_name": "InvalidRole"})
        )
        self.assertEqual(res_bad_role.status_code, 403)

    def test_user_lock_and_unlock_post_flow_updates_list_controls(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        lock_url = reverse("accounts:user_lock", kwargs={"pk": self.sales_user.pk})
        unlock_url = reverse("accounts:user_unlock", kwargs={"pk": self.sales_user.pk})

        res_lock = self.client.post(lock_url, {"reason": "Tạm nghỉ phép dài hạn"}, follow=True)
        self.assertRedirects(res_lock, reverse("accounts:user_list"))
        self.assertContains(res_lock, "Đã khóa tài khoản.")
        self.assertContains(res_lock, f'action="{unlock_url}"')
        self.assertNotContains(res_lock, f'action="{lock_url}"')

        res_unlock = self.client.post(unlock_url, follow=True)
        self.assertRedirects(res_unlock, reverse("accounts:user_list"))
        self.assertContains(res_unlock, "Đã mở khóa tài khoản.")
        self.assertContains(res_unlock, f'action="{lock_url}"')
        self.assertNotContains(res_unlock, f'action="{unlock_url}"')

    def test_user_edit_no_role_account_does_not_precheck_admin(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        edit_url = reverse("accounts:user_edit", kwargs={"pk": self.no_role_user.pk})

        res = self.client.get(edit_url)
        self.assertEqual(res.status_code, 200)
        forms_parsed = self._parse_forms(res)
        role_checkboxes = [
            inp
            for form in forms_parsed
            for inp in form["inputs"]
            if inp.get("type") == "checkbox" and inp.get("name") == "roles"
        ]
        self.assertEqual(len(role_checkboxes), len(ALL_ROLES))
        self.assertEqual([cb for cb in role_checkboxes if "checked" in cb], [])

        # Submitting email-only change without picking a role is rejected and mutates nothing
        res_post = self.client.post(edit_url, {"email": "new-norole@example.test"})
        self.assertEqual(res_post.status_code, 200)
        self.assertContains(res_post, 'id="id_roles_error"')
        self.no_role_user.refresh_from_db()
        self.assertEqual(self.no_role_user.email, "norole@example.test")
        self.assertEqual(get_user_roles(self.no_role_user), set())
        self.assertEqual(self.no_role_user.groups.count(), 0)

    def test_user_create_role_starts_empty_and_rejects_blank_role(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        url = reverse("accounts:user_create")

        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        html = res.content.decode("utf-8")
        empty_opt = '<option value="" selected>— Chọn vai trò —</option>'
        admin_opt = '<option value="Admin">Quản trị viên</option>'
        self.assertIn(empty_opt, html)
        self.assertLess(html.index(empty_opt), html.index(admin_opt))
        self.assertNotIn('<option value="Admin" selected>', html)

        # Submitting with blank role is rejected and creates no user
        res_post = self.client.post(
            url,
            {
                "username": "blank_role_user",
                "email": "blankrole@example.test",
                "password": self.PASSWORD,
                "employee": str(self.free_emp.pk),
                "role": "",
            },
        )
        self.assertEqual(res_post.status_code, 200)
        self.assertContains(res_post, 'id="id_role_error"')
        self.assertFalse(User.objects.filter(username="blank_role_user").exists())
        self.free_emp.refresh_from_db()
        self.assertIsNone(self.free_emp.user_id)

    def test_role_list_admin_count_includes_superusers_without_double_counting(self):
        from django.urls import reverse

        super_and_group = User.objects.create_superuser(
            username="root_in_group",
            email="rootgroup@example.test",
            password=self.PASSWORD,
        )
        super_and_group.groups.add(Group.objects.get(name=ADMIN))

        self.client.force_login(self.admin_user)
        res_roles = self.client.get(reverse("accounts:role_list"))
        res_users = self.client.get(reverse("accounts:user_list"))
        self.assertEqual(res_roles.status_code, 200)
        self.assertEqual(res_users.status_code, 200)

        # admin_user (group only) + root_admin (superuser only) + super_and_group (both, counted once) = 3
        admin_row = next(r for r in res_roles.context["role_rows"] if r["name"] == ADMIN)
        user_list_admin_count = sum(
            1 for r in res_users.context["user_rows"] if ROLE_LABELS[ADMIN] in r["role_labels"]
        )
        self.assertEqual(admin_row["user_count"], 3)
        self.assertEqual(admin_row["user_count"], user_list_admin_count)
        self.assertContains(
            res_roles,
            '<td role="cell" class="list-table__num" data-label="Số tài khoản">3</td>',
            html=True,
        )

    def test_user_edit_last_admin_error_uses_vietnamese_role_name(self):
        from django.urls import reverse

        # Make self.admin_user the only active admin
        self.superuser.is_active = False
        self.superuser.save(update_fields=["is_active"])

        self.client.force_login(self.admin_user)
        self_edit_url = reverse("accounts:user_edit", kwargs={"pk": self.admin_user.pk})
        res = self.client.post(
            self_edit_url,
            {"email": self.admin_user.email, "roles": [SALES]},
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'id="id_roles_error"')
        self.assertContains(
            res,
            "Không thể gỡ vai trò Quản trị viên của Quản trị viên hoạt động cuối cùng.",
        )
        self.assertNotContains(res, "vai trò Admin")
        self.assertNotContains(res, "của Admin")
        self.assertEqual(get_user_roles(self.admin_user), {ADMIN})

    def test_user_unlock_cases_unlinked_working_stopped_and_active(self):
        from datetime import date
        from django.urls import reverse
        from apps.common.models import AuditLog
        from apps.staff.models import Employee

        self.client.force_login(self.admin_user)
        list_url = reverse("accounts:user_list")

        # 1. Unlinked account: lock -> unlock round trip succeeds with audit log
        self.assertFalse(Employee.objects.filter(user=self.inv_user).exists())
        inv_lock_url = reverse("accounts:user_lock", kwargs={"pk": self.inv_user.pk})
        inv_unlock_url = reverse("accounts:user_unlock", kwargs={"pk": self.inv_user.pk})

        res_lock = self.client.post(inv_lock_url, {"reason": "Tạm khóa kiểm tra"}, follow=True)
        self.assertRedirects(res_lock, list_url)
        self.inv_user.refresh_from_db()
        self.assertFalse(self.inv_user.is_active)

        res_unlock_unlinked = self.client.post(inv_unlock_url, follow=True)
        self.assertRedirects(res_unlock_unlinked, list_url)
        self.assertContains(res_unlock_unlinked, "Đã mở khóa tài khoản.")
        self.inv_user.refresh_from_db()
        self.assertTrue(self.inv_user.is_active)
        unlock_log = AuditLog.objects.filter(
            action="account.unlock", target=f"user:{self.inv_user.pk}"
        ).first()
        self.assertIsNotNone(unlock_log)
        self.assertEqual(unlock_log.actor_id, self.admin_user.pk)
        self.assertEqual(unlock_log.detail, "Mở khóa tài khoản")

        # 2. Locked account linked to WORKING employee: unlock succeeds
        self.sales_user.is_active = False
        self.sales_user.save(update_fields=["is_active"])
        sales_unlock_url = reverse("accounts:user_unlock", kwargs={"pk": self.sales_user.pk})
        res_unlock_working = self.client.post(sales_unlock_url, follow=True)
        self.assertRedirects(res_unlock_working, list_url)
        self.assertContains(res_unlock_working, "Đã mở khóa tài khoản.")
        self.sales_user.refresh_from_db()
        self.assertTrue(self.sales_user.is_active)
        self.assertTrue(
            AuditLog.objects.filter(
                action="account.unlock", target=f"user:{self.sales_user.pk}"
            ).exists()
        )

        # 3. Locked account linked to STOPPED employee: refused, stays locked, no unlock audit log
        Employee.objects.create(
            full_name="Phạm Đã Nghỉ Việc",
            phone="0901000099",
            hire_date=date(2024, 1, 1),
            status=Employee.STOPPED,
            stop_reason="Nghỉ việc",
            stop_date=date(2025, 1, 1),
            user=self.locked_user,
        )
        locked_unlock_url = reverse("accounts:user_unlock", kwargs={"pk": self.locked_user.pk})
        res_unlock_stopped = self.client.post(locked_unlock_url, follow=True)
        self.assertRedirects(res_unlock_stopped, list_url)
        self.assertContains(res_unlock_stopped, "Nhân viên đã ngừng làm việc, không thể mở khóa.")
        self.locked_user.refresh_from_db()
        self.assertFalse(self.locked_user.is_active)
        self.assertFalse(
            AuditLog.objects.filter(
                action="account.unlock", target=f"user:{self.locked_user.pk}"
            ).exists()
        )

        # 4. Already active account: warning message, no new unlock audit log, GET stays 405
        before_count = AuditLog.objects.filter(
            action="account.unlock", target=f"user:{self.sales_user.pk}"
        ).count()
        res_active = self.client.post(sales_unlock_url, follow=True)
        self.assertRedirects(res_active, list_url)
        self.assertContains(res_active, "Tài khoản đang hoạt động.")
        self.sales_user.refresh_from_db()
        self.assertTrue(self.sales_user.is_active)
        self.assertEqual(
            AuditLog.objects.filter(
                action="account.unlock", target=f"user:{self.sales_user.pk}"
            ).count(),
            before_count,
        )
        self.assertEqual(self.client.get(sales_unlock_url).status_code, 405)

    def test_accounts_and_roles_ui_redesign_badges_cards_filters_and_disclosure_buttons(self):
        import re
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        user_url = reverse("accounts:user_list")
        res = self.client.get(user_url)
        html = res.content.decode("utf-8")

        # Card wrapper, unified filter bar, card table semantics, dot status badges, non-dot role badges.
        self.assertIn("list-filter-bar", html)
        self.assertIn("list-results-card", html)
        self.assertIn("list-table--cards", html)
        self.assertIn('role="table"', html)
        self.assertIn('role="columnheader"', html)
        self.assertIn('role="cell"', html)
        self.assertIn('class="list-table__wrap user-table__employee" data-label="Nhân viên"', html)
        self.assertIn('class="user-table__roles" data-label="Vai trò"', html)
        self.assertNotIn("list-table__stack", html)
        self.assertRegex(
            html,
            r'<td[^>]*data-label="Nhân viên"[^>]*>[\s\S]*?<span class="list-table__value">[\s\S]*?<a href="[^"]*" class="list-table__link list-table__title">',
        )
        self.assertIn('<span class="badge badge--dot badge--success">Đang hoạt động</span>', html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Đã khóa</span>', html)
        self.assertNotIn("badge--danger", html)
        self.assertIn('<span class="badge badge--role">Quản trị viên</span>', html)
        self.assertIn('<span class="badge badge--muted">Chưa gán vai trò</span>', html)

        # Lock disclosure trigger is outlined; only final "Xác nhận khóa" submit is solid red.
        self.assertIn(
            '<summary class="btn btn--danger-outline btn--sm inline-disclosure__summary">Khóa</summary>',
            html,
        )
        solid_danger_matches = re.findall(r'<[^>]*class="[^"]*\bbtn--danger\b(?!-outline)[^"]*"[^>]*>([^<]+)<', html)
        self.assertTrue(solid_danger_matches)
        self.assertTrue(all(label.strip() == "Xác nhận khóa" for label in solid_danger_matches))

        # Whitespace-only query counts as not filtered.
        self.assertNotContains(self.client.get(user_url, {"q": "   "}), "Xóa bộ lọc")

        # Role list & role permissions sit in cards with card-table semantics and non-dot badges.
        role_html = self.client.get(reverse("accounts:role_list")).content.decode("utf-8")
        self.assertIn("list-results-card", role_html)
        self.assertIn("list-table--cards", role_html)
        self.assertIn('role="table"', role_html)
        self.assertIn('data-label="Số tài khoản"', role_html)

        perm_html = self.client.get(
            reverse("accounts:role_permissions", kwargs={"role_name": ADMIN})
        ).content.decode("utf-8")
        self.assertIn("list-results-card", perm_html)
        self.assertIn("list-table--cards", perm_html)
        self.assertIn('<span class="badge badge--muted">Chỉ xem</span>', perm_html)




