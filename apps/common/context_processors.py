"""Template context processors and per-request navigation cache helpers."""

from apps.accounts.roles import get_role_labels, get_user_roles
from apps.common.navigation import build_navigation_menu


def get_request_user_roles(request) -> set[str]:
    """Return recognized role names for ``request.user``, cached per request."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return set()

    cache_key = user.pk
    if getattr(request, "_cached_user_roles_key", None) != cache_key:
        request._cached_user_roles = get_user_roles(user)
        request._cached_user_roles_key = cache_key
    return request._cached_user_roles


def get_request_navigation_context(request) -> dict:
    """Compute role-filtered sidebar menu and user metadata once per request."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {
            "nav_sections": [],
            "user_roles": set(),
            "user_role_labels": [],
            "user_display_name": "",
        }

    cache_key = (user.pk, request.path)
    if getattr(request, "_cached_nav_context_key", None) != cache_key:
        user_roles = get_request_user_roles(request)
        request._cached_nav_context = {
            "nav_sections": build_navigation_menu(user_roles, request.path),
            "user_roles": user_roles,
            "user_role_labels": get_role_labels(user_roles),
            "user_display_name": user.get_full_name().strip() or user.get_username(),
        }
        request._cached_nav_context_key = cache_key
    return dict(request._cached_nav_context)


def navigation(request):
    """Inject role-filtered sidebar menu and user identity for authenticated users."""
    return get_request_navigation_context(request)
