"""Template context processors shared across all pages."""

from apps.accounts.roles import get_role_labels, get_user_roles
from apps.common.navigation import build_navigation_menu


def navigation(request):
    """Inject role-filtered sidebar menu and user identity for authenticated users."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {
            "nav_sections": [],
            "user_roles": set(),
            "user_role_labels": [],
            "user_display_name": "",
        }

    user_roles = get_user_roles(user)
    return {
        "nav_sections": build_navigation_menu(user_roles, request.path),
        "user_roles": user_roles,
        "user_role_labels": get_role_labels(user_roles),
        "user_display_name": user.get_full_name().strip() or user.get_username(),
    }
