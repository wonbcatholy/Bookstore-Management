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
