from functools import wraps
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from .roles import ADMIN, SALES, INVENTORY, get_user_roles
ROLE_PERMISSIONS = {ADMIN: {"CN01", "CN02", "CN03", "CN04", "CN05_SELF", "CN05_MANAGE"}, SALES: {"CN01", "CN05_SELF"}, INVENTORY: {"CN01", "CN05_SELF"}}
def user_perm_codes(user):
    if not getattr(user, "is_active", False) or not user.is_authenticated: return set()
    roles = get_user_roles(user)
    return set().union(*(ROLE_PERMISSIONS.get(role, set()) for role in roles)) if roles else set()
def user_has_perm(user, code): return code in user_perm_codes(user)
def perm_required(*codes):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated: return redirect_to_login(request.get_full_path())
            if not request.user.is_active or not any(user_has_perm(request.user, c) for c in codes): raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapper
    return decorator
