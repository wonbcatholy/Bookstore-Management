"""Template context processors and per-request navigation cache helpers."""

from django.core.exceptions import SuspiciousOperation

from apps.accounts.roles import get_role_labels, get_user_roles
from apps.common.navigation import (
    build_navigation_menu,
    path_uses_navigation_query,
    resolve_not_found_back_link,
)


def _get_navigation_query_params(request, path: str) -> tuple[object, str]:
    """Read query params only when ``path`` needs them, ignoring oversized queries."""
    if not path_uses_navigation_query(path):
        return None, ""
    try:
        query_params = getattr(request, "GET", None)
    except SuspiciousOperation:
        return None, ""
    source_param = ""
    if query_params is not None and hasattr(query_params, "get"):
        raw_source = query_params.get("source")
        if isinstance(raw_source, str):
            source_param = raw_source
    return query_params, source_param


def get_request_user_roles(request) -> set[str]:
    """Return recognized role names for ``request.user``, cached per request."""
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return set()

    cache_key = user.pk
    if getattr(request, "_cached_user_roles_key", None) != cache_key:
        request._cached_user_roles = get_user_roles(user)
        request._cached_user_roles_key = cache_key
    return request._cached_user_roles


def get_request_navigation_context(request) -> dict:
    """Compute role-filtered sidebar menu and user metadata once per request."""
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return {
            "nav_sections": [],
            "user_roles": set(),
            "user_role_labels": [],
            "user_display_name": "",
            "not_found_back_link": None,
        }

    path = getattr(request, "path", "")
    if not isinstance(path, str):
        path = ""
    query_params, source_param = _get_navigation_query_params(request, path)

    cache_key = (user.pk, path, source_param)
    if getattr(request, "_cached_nav_context_key", None) != cache_key:
        user_roles = get_request_user_roles(request)
        nav_sections = build_navigation_menu(
            user_roles,
            path,
            query_params=query_params,
        )
        request._cached_nav_context = {
            "nav_sections": nav_sections,
            "user_roles": user_roles,
            "user_role_labels": get_role_labels(user_roles),
            "user_display_name": user.get_full_name().strip() or user.get_username(),
            "not_found_back_link": resolve_not_found_back_link(
                nav_sections,
                path,
            ),
        }
        request._cached_nav_context_key = cache_key
    return dict(request._cached_nav_context)


def navigation(request):
    """Inject role-filtered sidebar menu and user identity for authenticated users."""
    return get_request_navigation_context(request)
