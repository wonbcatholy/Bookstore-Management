"""Management command to seed development-only demo accounts for the 3 roles."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.roles import ADMIN, ALL_ROLES, INVENTORY, SALES

DEFAULT_DEMO_PASSWORD = "Demo@12345"

DEMO_ACCOUNTS: tuple[tuple[str, str, str, str], ...] = (
    ("admin_demo", ADMIN, "Quản trị viên", "Demo"),
    ("sales_demo", SALES, "Nhân viên bán hàng", "Demo"),
    ("inventory_demo", INVENTORY, "Nhân viên kho", "Demo"),
)


class Command(BaseCommand):
    help = "Create idempotent development demo users for Admin, Sales Staff, and Inventory Staff."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            default=DEFAULT_DEMO_PASSWORD,
            help=f"Password for newly created demo users (default: {DEFAULT_DEMO_PASSWORD}).",
        )
        parser.add_argument(
            "--reset-password",
            action="store_true",
            help="Also reset passwords for demo users that already exist.",
        )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                "Refusing to run seed_demo_users when DEBUG is False. "
                "Demo accounts are intended for local development only."
            )

        password = options["password"]
        if not password:
            raise CommandError("Password must not be empty.")
        reset_password = options["reset_password"]

        User = get_user_model()
        demo_usernames = [username for username, *_ in DEMO_ACCOUNTS]

        with transaction.atomic():
            existing_by_username = {
                user.username: user
                for user in User.objects.filter(username__in=demo_usernames)
            }
            privileged_usernames = [
                username
                for username in demo_usernames
                if username in existing_by_username
                and (
                    existing_by_username[username].is_staff
                    or existing_by_username[username].is_superuser
                )
            ]
            if privileged_usernames:
                names = ", ".join(privileged_usernames)
                raise CommandError(
                    f"Refusing to modify privileged (staff/superuser) account(s): {names}. "
                    "seed_demo_users only manages non-privileged demo accounts."
                )

            groups = {}
            for role_name in ALL_ROLES:
                group, _ = Group.objects.get_or_create(name=role_name)
                groups[role_name] = group

            created_users: list[str] = []
            existing_users: list[str] = []

            for username, role_name, first_name, last_name in DEMO_ACCOUNTS:
                group = groups[role_name]
                user = existing_by_username.get(username)

                if user is None:
                    user = User.objects.create_user(
                        username=username,
                        password=password,
                        first_name=first_name,
                        last_name=last_name,
                        is_staff=False,
                        is_superuser=False,
                    )
                    user.groups.add(group)
                    created_users.append(username)
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"Created demo user '{username}' (group: {role_name})."
                        )
                    )
                    continue

                notes: list[str] = []
                if not user.groups.filter(pk=group.pk).exists():
                    user.groups.add(group)
                    notes.append(f"added group {role_name}")

                if reset_password:
                    user.set_password(password)
                    user.save(update_fields=["password"])
                    notes.append("password reset")

                existing_users.append(username)
                suffix = f" ({', '.join(notes)})" if notes else ""
                self.stdout.write(f"Demo user '{username}' already exists{suffix}.")

        self.stdout.write(
            f"Summary: {len(created_users)} created, {len(existing_users)} already existed."
        )
