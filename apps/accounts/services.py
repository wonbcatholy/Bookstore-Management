from django.contrib.auth import get_user_model
from django.db import transaction
from apps.accounts.roles import ADMIN, get_user_roles
from apps.common.audit import log
from apps.common.exceptions import BusinessError

User = get_user_model()

@transaction.atomic
def lock_account(actor, user, reason):
    reason = (reason or '').strip()
    if not reason:
        raise BusinessError('Vui lòng nhập lý do khóa tài khoản.')
    target = User.objects.select_for_update().get(pk=user.pk)
    if not target.is_active:
        raise BusinessError('Tài khoản đã bị khóa từ trước.')
    if actor and actor.pk == target.pk:
        raise BusinessError('Bạn không thể tự khóa tài khoản của chính mình.')
    is_admin = ADMIN in get_user_roles(target)
    if is_admin:
        other_admins = User.objects.filter(is_active=True, groups__name=ADMIN).exclude(pk=target.pk).distinct()
        other_superusers = User.objects.filter(is_active=True, is_superuser=True).exclude(pk=target.pk)
        if not other_admins.exists() and not other_superusers.exists():
            raise BusinessError('Đây là Admin hoạt động cuối cùng, không thể khóa.')
    target.is_active = False
    target.save(update_fields=['is_active'])
    log(actor, 'account.lock', f'user:{target.pk}', reason)
    return target
