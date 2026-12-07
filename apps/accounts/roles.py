"""Role group constants and lookup helpers for the bookstore application."""

from collections.abc import Iterable

ADMIN = "Admin"
SALES = "Sales Staff"
INVENTORY = "Inventory Staff"

ALL_ROLES: tuple[str, ...] = (ADMIN, SALES, INVENTORY)

ROLE_LABELS: dict[str, str] = {
    ADMIN: "Quản trị viên",
    SALES: "Nhân viên bán hàng",
    INVENTORY: "Nhân viên kho",
}


def get_user_roles(user) -> set[str]:
    """Return the set of recognized role names assigned to ``user``.

    - Anonymous (or ``None``) users receive an empty set.
    - Superusers always include ``ADMIN``, even when they belong to no group.
    - Otherwise returns the user's groups restricted to ``ALL_ROLES``.
    """
    if user is None or not user.is_authenticated:
        return set()

    roles = set(
        user.groups.filter(name__in=ALL_ROLES).values_list("name", flat=True)
    )
    if user.is_superuser:
        roles.add(ADMIN)
    return roles


def get_role_labels(roles: Iterable[str]) -> list[str]:
    """Return Vietnamese role labels ordered consistently by ``ALL_ROLES``."""
    role_set = set(roles)
    return [ROLE_LABELS[role] for role in ALL_ROLES if role in role_set]
