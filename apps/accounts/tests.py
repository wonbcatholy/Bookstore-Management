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
        self.assertContains(res, f"{self.sales_emp.code} – {self.sales_emp.full_name}")
        self.assertContains(res, "root_admin")
        self.assertContains(res, "Quản trị viên")
        self.assertContains(res, "Nhân viên bán hàng")
        self.assertContains(res, "Nhân viên kho")
        self.assertContains(res, "Đang hoạt động")
        self.assertContains(res, "Đã khóa")

        # Own row must NOT have lock control
        self.assertNotContains(res, reverse("accounts:user_lock", kwargs={"pk": self.admin_user.pk}))

        # Another active user has inline <details> lock form with required reason & label + CSRF
        sales_lock_url = reverse("accounts:user_lock", kwargs={"pk": self.sales_user.pk})
        self.assertContains(res, "<details")
        self.assertContains(res, f'action="{sales_lock_url}"')
        self.assertContains(res, f'for="lock-reason-{self.sales_user.pk}"')
        self.assertContains(res, f'id="lock-reason-{self.sales_user.pk}"')
        self.assertContains(res, "csrfmiddlewaretoken")

        # Locked user has unlock POST form and no lock form
        locked_unlock_url = reverse("accounts:user_unlock", kwargs={"pk": self.locked_user.pk})
        locked_lock_url = reverse("accounts:user_lock", kwargs={"pk": self.locked_user.pk})
        self.assertContains(res, f'action="{locked_unlock_url}"')
        self.assertContains(res, "Mở khóa")
        self.assertNotContains(res, f'action="{locked_lock_url}"')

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
        self.assertContains(res, '<td class="data-table__number">2</td>', html=True)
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


