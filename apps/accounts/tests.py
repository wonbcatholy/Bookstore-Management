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

        # Unknown role name returns 404
        res_bad_role = self.client.get(
            reverse("accounts:role_permissions", kwargs={"role_name": "InvalidRole"})
        )
        self.assertEqual(res_bad_role.status_code, 404)

    def test_user_lock_and_unlock_post_flow_updates_list_controls(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        lock_url = reverse("accounts:user_lock", kwargs={"pk": self.sales_user.pk})
        unlock_url = reverse("accounts:user_unlock", kwargs={"pk": self.sales_user.pk})

        res_lock = self.client.post(lock_url, {"reason": "Tạm nghỉ phép dài hạn"}, follow=True)
        self.assertRedirects(res_lock, reverse("accounts:user_list"))
        self._assert_flash_message(res_lock, "success", f"Đã khóa tài khoản {self.sales_user.username}.")
        self.assertContains(res_lock, f'action="{unlock_url}"')
        self.assertNotContains(res_lock, f'action="{lock_url}"')

        res_unlock = self.client.post(unlock_url, follow=True)
        self.assertRedirects(res_unlock, reverse("accounts:user_list"))
        self._assert_flash_message(res_unlock, "success", f"Đã mở khóa tài khoản {self.sales_user.username}.")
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
        self._assert_flash_message(
            res_unlock_unlinked,
            "success",
            f"Đã mở khóa tài khoản {self.inv_user.username}.",
        )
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
        self._assert_flash_message(
            res_unlock_working,
            "success",
            f"Đã mở khóa tài khoản {self.sales_user.username}.",
        )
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
        self._assert_flash_message(
            res_active,
            "warning",
            f"Tài khoản {self.sales_user.username} đang hoạt động.",
        )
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

        # Lock disclosure trigger is outlined; reversible "Xác nhận khóa" uses primary (never solid red).
        self.assertIn(
            '<summary class="btn btn--danger-outline btn--sm inline-disclosure__summary">Khóa</summary>',
            html,
        )
        solid_danger_matches = re.findall(r'<[^>]*class="[^"]*\bbtn--danger\b(?!-outline)[^"]*"[^>]*>([^<]+)<', html)
        self.assertEqual(solid_danger_matches, [])
        primary_confirm_matches = re.findall(
            r'<button[^>]*class="[^"]*\bbtn--primary\b[^"]*"[^>]*>\s*Xác nhận khóa\s*</button>',
            html,
        )
        self.assertTrue(primary_confirm_matches)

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
        self.assertIn('data-label="Mô tả quyền"', perm_html)

    def test_account_lock_invalid_and_business_errors_rerender_open_panel_and_fallback_message(self):
        from unittest.mock import patch
        from urllib.parse import quote
        from django.urls import reverse
        from apps.common.exceptions import BusinessError

        self.client.force_login(self.admin_user)
        # Create 22 Vietnamese-email users so page 2 exists for keyword "nhân-viên"
        extra_users = []
        for idx in range(1, 23):
            extra_users.append(
                self._make_user(
                    f"nv_lock_{idx:02d}",
                    f"nv{idx:02d}@nhân-viên.test",
                    roles=(SALES,),
                )
            )
        target_p2 = extra_users[-1]  # nv_lock_22 -> on page 2
        other_p2 = extra_users[-2]  # nv_lock_21 -> also on page 2
        keyword = "nhân-viên"
        encoded_q = quote(keyword)

        # 1. Empty, whitespace, and >255 chars re-render HTTP 200 on same keyword & page 2
        for bad_reason in ("", "   ", "x" * 256):
            with self.subTest(bad_reason_len=len(bad_reason)):
                res = self.client.post(
                    f"{reverse('accounts:user_lock', kwargs={'pk': target_p2.pk})}?q={encoded_q}&page=2",
                    {"reason": bad_reason},
                )
                self.assertEqual(res.status_code, 200)
                self.assertTemplateUsed(res, "accounts/user_list.html")
                html = res.content.decode("utf-8")
                self.assertIn(f'value="{keyword}"', html)
                self.assertEqual(res.context["page_obj"].number, 2)
                # Only target row's disclosure is open
                self.assertEqual(html.count('<details class="inline-disclosure" open>'), 1)
                self.assertIn(f'id="lock-reason-{target_p2.pk}"', html)
                self.assertIn(f'aria-describedby="lock-reason-{target_p2.pk}_error"', html)
                self.assertIn('aria-invalid="true"', html)
                self.assertIn(f'id="lock-reason-{target_p2.pk}_error"', html)
                if bad_reason:
                    self.assertIn(f'value="{bad_reason}"', html)
                # Other row on same page is unaffected (no error, no aria-invalid)
                self.assertNotIn(f'id="lock-reason-{other_p2.pk}_error"', html)
                # No duplicate flash message
                self.assertEqual(list(res.context["messages"]), [])
                # Search form and pagination links point back to /accounts/ (never 405 on POST URL)
                self.assertIn(f'action="{reverse("accounts:user_list")}"', html)
                self.assertIn(f'href="{reverse("accounts:user_list")}?q={encoded_q}&amp;page=1"', html)

        # 2. Business error on an active visible row keeps HTML-escaped reason next to field
        other_admin = self._make_user("sole_admin", "sole@example.test", roles=(ADMIN,))
        xss_reason = '<script>alert("lock")</script>'
        with patch(
            "apps.accounts.views.lock_account",
            side_effect=BusinessError("Đây là Admin hoạt động cuối cùng, không thể khóa."),
        ):
            res_biz = self.client.post(
                f"{reverse('accounts:user_lock', kwargs={'pk': other_admin.pk})}?q=sole",
                {"reason": xss_reason},
            )
        self.assertEqual(res_biz.status_code, 200)
        self.assertContains(res_biz, '<details class="inline-disclosure" open>')
        self.assertContains(res_biz, "Đây là Admin hoạt động cuối cùng, không thể khóa.")
        self.assertNotContains(res_biz, xss_reason)
        self.assertContains(res_biz, "&lt;script&gt;alert(&quot;lock&quot;)&lt;/script&gt;")
        self.assertContains(res_biz, f'aria-describedby="lock-reason-{other_admin.pk}_error"')
        self.assertEqual(list(res_biz.context["messages"]), [])

        # 3. Lock form cannot be shown: already locked, own account, or row not on that page -> message shown
        expected_list_url = f"{reverse('accounts:user_list')}?q={encoded_q}&page=2"
        # Already locked
        res_already = self.client.post(
            f"{reverse('accounts:user_lock', kwargs={'pk': self.locked_user.pk})}?q={encoded_q}&page=2",
            {"reason": "Thử khóa lại"},
            follow=True,
        )
        self.assertRedirects(res_already, expected_list_url)
        self._assert_flash_message(res_already, "error", "Tài khoản đã bị khóa từ trước.")

        # Own account
        res_self = self.client.post(
            f"{reverse('accounts:user_lock', kwargs={'pk': self.admin_user.pk})}?q={encoded_q}&page=2",
            {"reason": "Tự khóa"},
            follow=True,
        )
        self.assertRedirects(res_self, expected_list_url)
        self._assert_flash_message(res_self, "error", "Bạn không thể tự khóa tài khoản của chính mình.")

        # Active other account NOT on that filtered page (sales_user doesn't match q="nhân-viên")
        res_offpage = self.client.post(
            f"{reverse('accounts:user_lock', kwargs={'pk': self.sales_user.pk})}?q={encoded_q}&page=2",
            {"reason": ""},
            follow=True,
        )
        self.assertRedirects(res_offpage, expected_list_url)
        self._assert_flash_message(res_offpage, "error", "Vui lòng nhập lý do khóa tài khoản.")

        # 4. GET on lock URL stays 405
        self.assertEqual(
            self.client.get(reverse("accounts:user_lock", kwargs={"pk": self.sales_user.pk})).status_code,
            405,
        )

    def test_account_edit_error_summary_focus_target_and_single_vietnamese_role_error(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        edit_url = reverse("accounts:user_edit", kwargs={"pk": self.sales_user.pk})

        # 1. None selected -> shared error summary with working link #id_roles_0, ONE Vietnamese message
        res_none = self.client.post(edit_url, {"email": "kept-email@example.test"})
        self.assertEqual(res_none.status_code, 200)
        self.assertContains(res_none, "data-error-summary")
        self.assertContains(res_none, "data-error-summary-autofocus")
        self.assertContains(res_none, 'href="#id_roles_0"')
        self.assertContains(res_none, 'id="id_roles_0"')
        self.assertContains(res_none, 'value="kept-email@example.test"')
        # Exactly one message inside id_roles_error (not two!)
        html_none = res_none.content.decode("utf-8")
        err_list_match = html_none.split('id="id_roles_error"', 1)[1].split("</ul>", 1)[0]
        self.assertEqual(err_list_match.count("<li>"), 1)
        self.assertIn("Tài khoản phải có ít nhất một vai trò.", err_list_match)
        self.assertNotIn("Trường này là bắt buộc.", html_none)

        # 2. Removing last admin -> error summary at top with #id_roles_0 link, submitted email & role kept
        self.superuser.is_active = False
        self.superuser.save(update_fields=["is_active"])
        self_edit_url = reverse("accounts:user_edit", kwargs={"pk": self.admin_user.pk})
        res_last = self.client.post(
            self_edit_url,
            {"email": "new-admin@example.test", "roles": [SALES]},
        )
        self.assertEqual(res_last.status_code, 200)
        self.assertContains(res_last, "data-error-summary")
        self.assertContains(res_last, 'href="#id_roles_0"')
        self.assertContains(res_last, "Không thể gỡ vai trò Quản trị viên của Quản trị viên hoạt động cuối cùng.")
        self.assertContains(res_last, 'value="new-admin@example.test"')
        self.assertContains(res_last, 'value="Sales Staff" id="id_roles_1" aria-invalid="true" checked', html=False)

        # 3. Changing own roles (another active admin exists) -> error summary + kept choices
        self.superuser.is_active = True
        self.superuser.save(update_fields=["is_active"])
        res_self = self.client.post(
            self_edit_url,
            {"email": "self-keep@example.test", "roles": [ADMIN, INVENTORY]},
        )
        self.assertEqual(res_self.status_code, 200)
        self.assertContains(res_self, "data-error-summary")
        self.assertContains(res_self, 'href="#id_roles_0"')
        self.assertContains(res_self, "Bạn không thể tự thay đổi vai trò của chính mình.")
        self.assertContains(res_self, 'value="self-keep@example.test"')
        self.assertIn('value="Inventory Staff"', res_self.content.decode("utf-8"))

    def test_account_list_pagination_summary_query_count_and_context_round_trips(self):
        from urllib.parse import quote
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        list_url = reverse("accounts:user_list")

        # Measure baseline query count with small dataset (6 users)
        with CaptureQueriesContext(connection) as small_ctx:
            res_small = self.client.get(list_url)
        small_query_count = len(small_ctx)
        self.assertGreater(small_query_count, 0)
        self.assertEqual(res_small.status_code, 200)
        self.assertEqual(len(res_small.context["user_rows"]), 6)
        self.assertContains(
            res_small,
            "Hiển thị <strong>1–6</strong> trong tổng số <strong>6</strong> tài khoản.",
            html=True,
        )

        # Add 25 more users (31 total -> 2 pages: 20 + 11) with Vietnamese keyword in email
        created_vn = []
        for idx in range(1, 26):
            created_vn.append(
                self._make_user(
                    f"acc_vn_{idx:02d}",
                    f"user{idx:02d}@nhà-sách.vn",
                    roles=(SALES,),
                )
            )

        with self.assertNumQueries(small_query_count):
            res_p1 = self.client.get(list_url)
        self.assertEqual(res_p1.status_code, 200)
        self.assertEqual(len(res_p1.context["user_rows"]), 20)
        self.assertContains(
            res_p1,
            "Hiển thị <strong>1–20</strong> trong tổng số <strong>31</strong> tài khoản.",
            html=True,
        )
        self.assertContains(res_p1, 'aria-current="page"')
        self.assertContains(res_p1, 'href="?page=2"')

        # Filtered Vietnamese keyword + page 2 round trips
        kw = "nhà-sách"
        encoded_kw = quote(kw)
        res_f2 = self.client.get(list_url, {"q": kw, "page": "2"})
        self.assertEqual(res_f2.status_code, 200)
        self.assertEqual(len(res_f2.context["user_rows"]), 5)
        self.assertContains(
            res_f2,
            "Tìm thấy <strong>25</strong> tài khoản phù hợp (hiển thị 21–25).",
            html=True,
        )
        self.assertContains(res_f2, f'href="?q={encoded_kw}&amp;page=1"')

        target_user = created_vn[-1]  # acc_vn_25 on page 2
        expected_return = f"{list_url}?q={encoded_kw}&page=2"
        edit_url = f"{reverse('accounts:user_edit', kwargs={'pk': target_user.pk})}?q={encoded_kw}&page=2"
        lock_url = f"{reverse('accounts:user_lock', kwargs={'pk': target_user.pk})}?q={encoded_kw}&page=2"
        unlock_url = f"{reverse('accounts:user_unlock', kwargs={'pk': target_user.pk})}?q={encoded_kw}&page=2"

        self.assertContains(res_f2, f'href="{edit_url.replace("&", "&amp;")}"')
        self.assertContains(res_f2, f'action="{lock_url.replace("&", "&amp;")}"')

        # Edit GET keeps "Quay lại" & "Hủy" back to filtered page 2; POST redirects there
        res_edit_get = self.client.get(edit_url)
        self.assertEqual(res_edit_get.status_code, 200)
        self.assertContains(res_edit_get, f'href="{expected_return.replace("&", "&amp;")}"', count=2)
        res_edit_post = self.client.post(
            edit_url,
            {"email": f"updated25@{kw}.vn", "roles": [SALES, INVENTORY]},
            follow=True,
        )
        self.assertRedirects(res_edit_post, expected_return)
        self._assert_flash_message(
            res_edit_post,
            "success",
            f"Đã cập nhật tài khoản {target_user.username}.",
        )

        # Lock -> redirects back to filtered page 2; Unlock -> redirects back to filtered page 2
        res_lock = self.client.post(lock_url, {"reason": "Tạm khóa kiểm tra"}, follow=True)
        self.assertRedirects(res_lock, expected_return)
        self._assert_flash_message(
            res_lock,
            "success",
            f"Đã khóa tài khoản {target_user.username}.",
        )

        res_unlock = self.client.post(unlock_url, follow=True)
        self.assertRedirects(res_unlock, expected_return)
        self._assert_flash_message(
            res_unlock,
            "success",
            f"Đã mở khóa tài khoản {target_user.username}.",
        )

        # Empty result has NO "0–0" range
        res_empty = self.client.get(list_url, {"q": "khong-ton-tai-999"})
        self.assertEqual(res_empty.status_code, 200)
        self.assertNotContains(res_empty, "0–0")
        self.assertNotContains(res_empty, "list-results-card__summary")

        # Invalid/out-of-range page and malformed context params never 500 and never open-redirect
        for bad_params in (
            {"page": "abc"},
            {"page": "0"},
            {"page": "-5"},
            {"page": "999999999999999999"},
            {"page": "\x00"},
            {"page": "١٢"},
            {"q": "bad\x00query"},
            {"q": "x" * 300},
        ):
            with self.subTest(bad_params=bad_params):
                self.assertEqual(self.client.get(list_url, bad_params).status_code, 200)

        res_malicious = self.client.get(
            reverse("accounts:user_edit", kwargs={"pk": self.sales_user.pk}),
            {
                "next": "https://evil.example/phish",
                "q": "bad\x00null",
                "page": "١٢",
                "unknown": "dropme",
            },
        )
        self.assertEqual(res_malicious.status_code, 200)
        self.assertNotContains(res_malicious, "evil.example")
        self.assertNotContains(res_malicious, "dropme")
        self.assertEqual(res_malicious.context["back_url"], list_url)
        # Sidebar link + "Quay lại" + "Hủy" all point to plain list_url
        self.assertContains(res_malicious, f'href="{list_url}"', count=3)

    def test_account_create_and_update_audit_logs_and_messages_use_vietnamese_role_labels(self):
        from django.urls import reverse
        from apps.common.models import AuditLog

        self.client.force_login(self.admin_user)

        # Create account
        res_create = self.client.post(
            reverse("accounts:user_create"),
            {
                "username": "new_sales_u",
                "email": "newsales@example.test",
                "password": self.PASSWORD,
                "employee": str(self.free_emp.pk),
                "role": SALES,
            },
            follow=True,
        )
        self.assertRedirects(res_create, reverse("accounts:user_list"))
        self._assert_flash_message(
            res_create,
            "success",
            f"Đã tạo tài khoản new_sales_u và liên kết hồ sơ nhân viên {self.free_emp.code}.",
        )
        created_user = User.objects.get(username="new_sales_u")
        create_log = AuditLog.objects.get(action="account.create", target=f"user:{created_user.pk}")
        self.assertIn("Nhân viên bán hàng", create_log.detail)
        self.assertIn(self.free_emp.code, create_log.detail)
        self.assertNotIn("Sales Staff", create_log.detail)
        self.assertNotIn("employee:", create_log.detail)
        self.assertNotIn("role:", create_log.detail)

        # Update account
        res_edit = self.client.post(
            reverse("accounts:user_edit", kwargs={"pk": created_user.pk}),
            {"email": "updated-sales@example.test", "roles": [SALES, INVENTORY]},
            follow=True,
        )
        self.assertRedirects(res_edit, reverse("accounts:user_list"))
        self._assert_flash_message(res_edit, "success", "Đã cập nhật tài khoản new_sales_u.")
        update_log = AuditLog.objects.get(action="account.update", target=f"user:{created_user.pk}")
        self.assertIn("Nhân viên bán hàng", update_log.detail)
        self.assertIn("Nhân viên kho", update_log.detail)
        self.assertIn("updated-sales@example.test", update_log.detail)
        self.assertNotIn("Sales Staff", update_log.detail)
        self.assertNotIn("Inventory Staff", update_log.detail)
        self.assertNotIn("updated to", update_log.detail)
        self.assertNotIn("roles", update_log.detail)

    def test_role_permissions_mobile_data_label_for_both_variants_and_404_vs_403(self):
        from django.template.loader import render_to_string
        from django.urls import reverse

        # Both row variants in role_permissions.html have data-label="Mô tả quyền"
        fallback_html = render_to_string(
            "accounts/role_permissions.html",
            {
                "role": SALES,
                "role_label": ROLE_LABELS[SALES],
                "permissions": ["FUTURE_PERM"],
                "permission_items": [],
                "user": self.admin_user,
            },
        )
        self.assertIn('data-label="Mô tả quyền"', fallback_html)
        self.assertIn("FUTURE_PERM", fallback_html)

        # Unknown role name returns project's 404 page with back link to /roles/ for CN03 users,
        # and still returns 403 for users without CN03.
        unknown_url = reverse("accounts:role_permissions", kwargs={"role_name": "UnknownRole"})
        role_list_url = reverse("accounts:role_list")

        with override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"]):
            self.client.force_login(self.admin_user)
            res_404 = self.client.get(unknown_url)
            self.assertEqual(res_404.status_code, 404)
            self.assertTemplateUsed(res_404, "404.html")
            self.assertContains(res_404, f'href="{role_list_url}"', status_code=404)
            self.assertContains(res_404, "Quay lại vai trò và phân quyền", status_code=404)

            for forbidden_user in (self.sales_user, self.inv_user, self.no_role_user):
                self.client.force_login(forbidden_user)
                with self.subTest(user=forbidden_user.username):
                    res_403 = self.client.get(unknown_url)
                    self.assertEqual(res_403.status_code, 403)

    def test_user_edit_rejects_removing_admin_from_no_group_and_group_superusers(self):
        from django.urls import reverse
        from apps.common.models import AuditLog

        expected_error = (
            "Tài khoản quản trị hệ thống (superuser) luôn có vai trò Quản trị viên, không thể gỡ tại đây."
        )
        group_superuser = User.objects.create_superuser(
            username="root_group_admin",
            email="rootgroup@example.test",
            password=self.PASSWORD,
        )
        group_superuser.groups.add(
            Group.objects.get(name=ADMIN),
            Group.objects.get(name=SALES),
        )

        # Another active admin exists (self.admin_user); superusers still cannot lose Admin.
        self.client.force_login(self.admin_user)
        cases = [
            ("no_group_superuser", self.superuser, [], {ADMIN}),
            ("group_superuser", group_superuser, [ADMIN, SALES], {ADMIN, SALES}),
        ]
        for label, target_user, expected_groups, expected_roles in cases:
            edit_url = reverse("accounts:user_edit", kwargs={"pk": target_user.pk})
            original_email = target_user.email
            for submit_label, post_data in (
                ("other_role_only", {"email": f"changed-{label}@example.test", "roles": [SALES]}),
                ("empty_roles", {"email": f"empty-{label}@example.test"}),
            ):
                with self.subTest(case=label, submit=submit_label):
                    res = self.client.post(edit_url, post_data)
                    self.assertEqual(res.status_code, 200)
                    self.assertContains(res, "data-error-summary")
                    self.assertContains(res, 'href="#id_roles_0"')
                    self.assertContains(res, 'id="id_roles_error"')
                    self.assertContains(res, expected_error)
                    self.assertContains(res, f'value="{post_data["email"]}"')

                    html = res.content.decode("utf-8")
                    err_list = html.split('id="id_roles_error"', 1)[1].split("</ul>", 1)[0]
                    self.assertEqual(err_list.count("<li>"), 1)
                    self.assertIn(expected_error, err_list)

                    role_inputs = {
                        inp["value"]: inp
                        for form in self._parse_forms(res)
                        for inp in form["inputs"]
                        if inp.get("type") == "checkbox" and inp.get("name") == "roles"
                    }
                    self.assertNotIn("checked", role_inputs[ADMIN])
                    if "roles" in post_data:
                        self.assertIn("checked", role_inputs[SALES])
                    else:
                        self.assertNotIn("checked", role_inputs[SALES])

                    self.assertEqual(list(res.context["messages"]), [])
                    self.assertNotContains(res, "Đã cập nhật")

                    target_user.refresh_from_db()
                    self.assertEqual(target_user.email, original_email)
                    self.assertTrue(target_user.is_superuser)
                    self.assertEqual(
                        sorted(target_user.groups.values_list("name", flat=True)),
                        sorted(expected_groups),
                    )
                    self.assertEqual(get_user_roles(target_user), expected_roles)
                    self.assertEqual(AuditLog.objects.filter(target=f"user:{target_user.pk}").count(), 0)

        # Self-editing superuser unticking Admin also gets the superuser error (not self-role error).
        self.client.force_login(self.superuser)
        res_self = self.client.post(
            reverse("accounts:user_edit", kwargs={"pk": self.superuser.pk}),
            {"email": "self-remove@example.test", "roles": [SALES]},
        )
        self.assertEqual(res_self.status_code, 200)
        self.assertContains(res_self, expected_error)
        self.assertNotContains(res_self, "Bạn không thể tự thay đổi vai trò của chính mình.")
        self.superuser.refresh_from_db()
        self.assertEqual(self.superuser.email, "root@example.test")
        self.assertTrue(self.superuser.is_superuser)
        self.assertEqual(AuditLog.objects.filter(target=f"user:{self.superuser.pk}").count(), 0)

        # Even when no other active admin exists, superuser gets the superuser error (not last-admin).
        all_admin_pks = [self.admin_user.pk, self.superuser.pk, group_superuser.pk]
        for label, target_user, expected_groups, expected_roles in cases:
            with self.subTest(sole_active_admin=label):
                User.objects.filter(pk__in=all_admin_pks).update(is_active=False)
                User.objects.filter(pk=target_user.pk).update(is_active=True)
                target_user.refresh_from_db()
                active_admin_pks = set(
                    User.objects.filter(is_active=True, groups__name=ADMIN).values_list("pk", flat=True)
                ) | set(
                    User.objects.filter(is_active=True, is_superuser=True).values_list("pk", flat=True)
                )
                self.assertEqual(active_admin_pks, {target_user.pk})

                self.client.force_login(target_user)
                original_email = target_user.email
                res_sole = self.client.post(
                    reverse("accounts:user_edit", kwargs={"pk": target_user.pk}),
                    {"email": f"sole-{label}@example.test", "roles": [SALES]},
                )
                self.assertEqual(res_sole.status_code, 200)
                self.assertContains(res_sole, 'id="id_roles_error"')
                self.assertContains(res_sole, expected_error)
                self.assertNotContains(res_sole, "Quản trị viên hoạt động cuối cùng")
                self.assertEqual(list(res_sole.context["messages"]), [])

                target_user.refresh_from_db()
                self.assertEqual(target_user.email, original_email)
                self.assertTrue(target_user.is_superuser)
                self.assertEqual(
                    sorted(target_user.groups.values_list("name", flat=True)),
                    sorted(expected_groups),
                )
                self.assertEqual(get_user_roles(target_user), expected_roles)
                self.assertEqual(AuditLog.objects.filter(target=f"user:{target_user.pk}").count(), 0)

    def test_user_edit_superuser_with_admin_ticked_allows_email_and_other_roles(self):
        from django.urls import reverse
        from apps.common.models import AuditLog

        self.client.force_login(self.admin_user)
        edit_url = reverse("accounts:user_edit", kwargs={"pk": self.superuser.pk})

        # Add Sales Staff and update email while keeping Admin ticked.
        res_add = self.client.post(
            edit_url,
            {"email": "root-sales@example.test", "roles": [ADMIN, SALES]},
            follow=True,
        )
        self.assertRedirects(res_add, reverse("accounts:user_list"))
        self._assert_flash_message(res_add, "success", f"Đã cập nhật tài khoản {self.superuser.username}.")
        self.superuser.refresh_from_db()
        self.assertEqual(self.superuser.email, "root-sales@example.test")
        self.assertTrue(self.superuser.is_superuser)
        self.assertEqual(
            sorted(self.superuser.groups.values_list("name", flat=True)),
            sorted([ADMIN, SALES]),
        )
        self.assertEqual(get_user_roles(self.superuser), {ADMIN, SALES})
        self.assertEqual(
            AuditLog.objects.filter(action="account.update", target=f"user:{self.superuser.pk}").count(),
            1,
        )

        # Remove Sales Staff and update email while keeping Admin ticked.
        res_remove = self.client.post(
            edit_url,
            {"email": "root-only@example.test", "roles": [ADMIN]},
            follow=True,
        )
        self.assertRedirects(res_remove, reverse("accounts:user_list"))
        self._assert_flash_message(res_remove, "success", f"Đã cập nhật tài khoản {self.superuser.username}.")
        self.superuser.refresh_from_db()
        self.assertEqual(self.superuser.email, "root-only@example.test")
        self.assertTrue(self.superuser.is_superuser)
        self.assertEqual(list(self.superuser.groups.values_list("name", flat=True)), [ADMIN])
        self.assertEqual(get_user_roles(self.superuser), {ADMIN})
        self.assertEqual(
            AuditLog.objects.filter(action="account.update", target=f"user:{self.superuser.pk}").count(),
            2,
        )

        # Self-editing superuser keeping Admin ticked still cannot change their own other roles.
        self.client.force_login(self.superuser)
        res_get = self.client.get(edit_url)
        self.assertContains(res_get, '<span class="form-required" aria-hidden="true"> *</span>', count=2)
        res_self = self.client.post(
            edit_url,
            {"email": "self-keep@example.test", "roles": [ADMIN, INVENTORY]},
        )
        self.assertEqual(res_self.status_code, 200)
        self.assertContains(res_self, "Bạn không thể tự thay đổi vai trò của chính mình.")
        self.superuser.refresh_from_db()
        self.assertEqual(self.superuser.email, "root-only@example.test")
        self.assertEqual(get_user_roles(self.superuser), {ADMIN})

    def test_user_edit_normal_admin_removal_still_works_when_other_admin_exists(self):
        from django.urls import reverse

        other_admin = self._make_user("other_admin", "otheradmin@example.test", roles=(ADMIN,))
        self.client.force_login(self.admin_user)
        res = self.client.post(
            reverse("accounts:user_edit", kwargs={"pk": other_admin.pk}),
            {"email": "demoted@example.test", "roles": [SALES]},
            follow=True,
        )
        self.assertRedirects(res, reverse("accounts:user_list"))
        self._assert_flash_message(res, "success", "Đã cập nhật tài khoản other_admin.")
        other_admin.refresh_from_db()
        self.assertEqual(other_admin.email, "demoted@example.test")
        self.assertFalse(other_admin.is_superuser)
        self.assertEqual(list(other_admin.groups.values_list("name", flat=True)), [SALES])
        self.assertEqual(get_user_roles(other_admin), {SALES})

    def test_user_create_short_password_shows_vietnamese_messages_and_keeps_all_validators(self):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        url = reverse("accounts:user_create")

        res = self.client.post(
            url,
            {
                "username": "short_pw_user",
                "email": "shortpw@example.test",
                "password": "123",
                "employee": str(self.free_emp.pk),
                "role": SALES,
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "data-error-summary")
        self.assertContains(res, 'id="id_password_error"')
        self.assertContains(
            res, "Mật khẩu quá ngắn. Mật khẩu phải chứa ít nhất 8 ký tự."
        )
        self.assertContains(res, "Mật khẩu này quá phổ biến.")
        self.assertContains(res, "Mật khẩu này hoàn toàn là số.")
        self.assertNotContains(res, "This password is too short")
        self.assertFalse(User.objects.filter(username="short_pw_user").exists())

        # Direct validate_password calls use the same Vietnamese messages for all validators.
        with self.assertRaises(ValidationError) as ctx_short_only:
            validate_password("K9m!qR2")
        self.assertEqual(
            ctx_short_only.exception.messages,
            ["Mật khẩu quá ngắn. Mật khẩu phải chứa ít nhất 8 ký tự."],
        )

        # Exactly 8 strong characters passes.
        validate_password("K9m!qR2z")

        with self.assertRaises(ValidationError) as ctx_common:
            validate_password("password")
        self.assertIn("Mật khẩu này quá phổ biến.", ctx_common.exception.messages)

        with self.assertRaises(ValidationError) as ctx_numeric:
            validate_password("84729104")
        self.assertIn("Mật khẩu này hoàn toàn là số.", ctx_numeric.exception.messages)

        with self.assertRaises(ValidationError) as ctx_similar:
            validate_password("freshuser1", user=User(username="freshuser"))
        self.assertTrue(
            any("quá giống" in msg for msg in ctx_similar.exception.messages),
            ctx_similar.exception.messages,
        )

    def test_user_create_rejects_passwords_similar_to_username_or_email(self):
        from django.urls import reverse

        self.client.force_login(self.admin_user)
        url = reverse("accounts:user_create")

        # 1. Password too similar to username -> rejected at password field, nothing created, password not echoed.
        res_user_sim = self.client.post(
            url,
            {
                "username": "freshuser",
                "email": "unrelated@nhasach.vn",
                "password": "freshuser1",
                "employee": str(self.free_emp.pk),
                "role": SALES,
            },
        )
        self.assertEqual(res_user_sim.status_code, 200)
        self.assertContains(res_user_sim, 'id="id_password_error"')
        self.assertContains(res_user_sim, 'href="#id_password"')
        self.assertContains(res_user_sim, "Mật khẩu quá giống với Tên đăng nhập.")
        self.assertContains(res_user_sim, 'value="freshuser"')
        self.assertContains(res_user_sim, 'value="unrelated@nhasach.vn"')
        self.assertNotContains(res_user_sim, "freshuser1")
        self.assertFalse(User.objects.filter(username="freshuser").exists())

        # 2. Password too similar to email -> rejected at password field, nothing created, password not echoed.
        res_email_sim = self.client.post(
            url,
            {
                "username": "normaluser",
                "email": "thanhphuong@nhasach.vn",
                "password": "thanhphuong1",
                "employee": str(self.free_emp.pk),
                "role": SALES,
            },
        )
        self.assertEqual(res_email_sim.status_code, 200)
        self.assertContains(res_email_sim, 'id="id_password_error"')
        self.assertContains(res_email_sim, 'href="#id_password"')
        self.assertContains(res_email_sim, "Mật khẩu quá giống với địa chỉ email.")
        self.assertContains(res_email_sim, 'value="normaluser"')
        self.assertContains(res_email_sim, 'value="thanhphuong@nhasach.vn"')
        self.assertNotContains(res_email_sim, "thanhphuong1")
        self.assertFalse(User.objects.filter(username="normaluser").exists())

        # 3. Password errors still appear when username or email are missing or invalid.
        res_bad_both = self.client.post(
            url,
            {
                "username": "",
                "email": "not-an-email",
                "password": "123",
                "employee": str(self.free_emp.pk),
                "role": SALES,
            },
        )
        self.assertEqual(res_bad_both.status_code, 200)
        self.assertIn("username", res_bad_both.context["form"].errors)
        self.assertIn("email", res_bad_both.context["form"].errors)
        self.assertIn("password", res_bad_both.context["form"].errors)
        self.assertContains(
            res_bad_both, "Mật khẩu quá ngắn. Mật khẩu phải chứa ít nhất 8 ký tự."
        )

        res_bad_email_sim_user = self.client.post(
            url,
            {
                "username": "freshuser",
                "email": "not-an-email",
                "password": "freshuser1",
                "employee": str(self.free_emp.pk),
                "role": SALES,
            },
        )
        self.assertEqual(res_bad_email_sim_user.status_code, 200)
        self.assertIn("email", res_bad_email_sim_user.context["form"].errors)
        self.assertContains(
            res_bad_email_sim_user, "Mật khẩu quá giống với Tên đăng nhập."
        )
        self.assertNotContains(res_bad_email_sim_user, "freshuser1")

        # 4. Unrelated strong password is still accepted.
        res_ok = self.client.post(
            url,
            {
                "username": "freshuser",
                "email": "thanhphuong@nhasach.vn",
                "password": self.PASSWORD,
                "employee": str(self.free_emp.pk),
                "role": SALES,
            },
        )
        self.assertRedirects(res_ok, reverse("accounts:user_list"))
        self.assertTrue(User.objects.filter(username="freshuser").exists())

