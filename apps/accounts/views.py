from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from apps.common.audit import log
from apps.common.exceptions import BusinessError
from apps.common.query import (
    append_query,
    clean_positive_page,
    clean_search_text,
)
from apps.staff.models import Employee
from .forms import AccountCreateForm, AccountEditForm, ReasonForm
from .permissions import perm_required
from .roles import ALL_ROLES, ADMIN, INVENTORY, ROLE_LABELS, SALES, get_role_labels, get_user_roles
from .services import lock_account

User = get_user_model()
PAGE_SIZE = 20

ROLE_DESCRIPTIONS = {
    ADMIN: 'Toàn quyền quản trị tài khoản, nhân sự, chấm công và vận hành cửa hàng.',
    SALES: 'Thực hiện bán hàng, quản lý khách hàng và chấm công cá nhân.',
    INVENTORY: 'Quản lý danh mục sách, nhập kho, nhà cung cấp và chấm công cá nhân.',
}

PERMISSION_LABELS = {
    'CN01': ('Đăng nhập và đăng xuất', 'Truy cập hệ thống bằng tài khoản được cấp và kết thúc phiên làm việc.'),
    'CN02': ('Quản lý tài khoản người dùng', 'Xem danh sách, tạo mới, cập nhật, khóa và mở khóa tài khoản.'),
    'CN03': ('Vai trò và phân quyền', 'Xem danh sách vai trò và các quyền được gán cho từng vai trò.'),
    'CN04': ('Quản lý hồ sơ nhân viên', 'Tra cứu, thêm mới, cập nhật và ngừng hoạt động hồ sơ nhân viên.'),
    'CN05_SELF': ('Chấm công cá nhân', 'Ghi nhận giờ vào ca, ra ca và xem lịch sử chấm công của bản thân.'),
    'CN05_MANAGE': ('Quản lý chấm công', 'Tra cứu, bổ sung và điều chỉnh dữ liệu chấm công của toàn bộ nhân viên.'),
}


def _encode_account_query(*, keyword: str = '', page: str = '') -> str:
    preserved = QueryDict(mutable=True)
    if keyword:
        preserved['q'] = keyword
    if page:
        preserved['page'] = page
    return preserved.urlencode()


def _build_account_query(
    params,
    *,
    include_page: bool = True,
    page_override: int | None = None,
) -> str:
    keyword = clean_search_text(params.get('q'), max_length=255)
    page = ''
    if page_override is not None:
        if page_override > 1:
            page = str(page_override)
    elif include_page:
        page = clean_positive_page(params.get('page'))
    return _encode_account_query(keyword=keyword, page=page)


def _account_list_url(query_string: str = '') -> str:
    return append_query(reverse('accounts:user_list'), query_string)


def _build_pagination_links(page_obj, query_string: str, base_url: str):
    """Build absolute-path pagination links when rendering the list from a POST URL."""
    if not base_url or not page_obj.has_other_pages():
        return None, None, None

    def _page_url(page_number: int) -> str:
        params = QueryDict(query_string or '', mutable=True)
        params['page'] = str(page_number)
        return append_query(base_url, params.urlencode())

    prev_url = _page_url(page_obj.previous_page_number()) if page_obj.has_previous() else None
    next_url = _page_url(page_obj.next_page_number()) if page_obj.has_next() else None
    ellipsis = page_obj.paginator.ELLIPSIS
    items = []
    for entry in page_obj.paginator.get_elided_page_range(
        page_obj.number, on_each_side=2, on_ends=1
    ):
        if entry == ellipsis:
            items.append({'is_ellipsis': True, 'label': str(ellipsis)})
        else:
            page_num = int(entry)
            items.append({
                'is_ellipsis': False,
                'number': page_num,
                'label': str(page_num),
                'url': _page_url(page_num),
                'is_current': page_num == page_obj.number,
            })
    return items, prev_url, next_url


def _build_account_list_context(
    request,
    *,
    q: str,
    raw_page,
    failed_lock_pk: int | None = None,
    failed_lock_form: ReasonForm | None = None,
    pagination_base_url: str = '',
) -> tuple[dict, bool]:
    users = (
        User.objects.prefetch_related('groups')
        .select_related('employee')
        .order_by('username', 'pk')
    )
    if q:
        users = users.filter(Q(username__icontains=q) | Q(email__icontains=q))

    page_obj = Paginator(users, PAGE_SIZE).get_page(raw_page)
    page_users = list(page_obj.object_list)
    filter_query = _encode_account_query(keyword=q)
    page_str = str(page_obj.number) if page_obj.number > 1 else ''
    item_query = _encode_account_query(keyword=q, page=page_str)

    user_rows = []
    lock_form_visible = False
    for u in page_users:
        role_names = {g.name for g in u.groups.all() if g.name in ALL_ROLES}
        if u.is_superuser:
            role_names.add(ADMIN)
        try:
            emp = u.employee
        except Employee.DoesNotExist:
            emp = None
        can_lock = u.is_active and u.pk != request.user.pk
        is_failed_lock = can_lock and failed_lock_pk is not None and u.pk == failed_lock_pk
        if is_failed_lock:
            lock_form_visible = True
            lock_form = failed_lock_form
        elif can_lock:
            lock_form = ReasonForm(auto_id=f'lock-%s-{u.pk}')
        else:
            lock_form = None
        user_rows.append({
            'user': u,
            'employee': emp,
            'role_labels': get_role_labels(role_names),
            'status_label': 'Đang hoạt động' if u.is_active else 'Đã khóa',
            'status_variant': 'success' if u.is_active else 'neutral',
            'edit_url': append_query(reverse('accounts:user_edit', kwargs={'pk': u.pk}), item_query),
            'lock_url': append_query(reverse('accounts:user_lock', kwargs={'pk': u.pk}), item_query),
            'unlock_url': append_query(reverse('accounts:user_unlock', kwargs={'pk': u.pk}), item_query),
            'can_lock': can_lock,
            'lock_open': is_failed_lock,
            'lock_form': lock_form,
        })

    page_items, prev_page_url, next_page_url = _build_pagination_links(
        page_obj, filter_query, pagination_base_url
    )
    context = {
        'users': page_users,
        'user_rows': user_rows,
        'page_obj': page_obj,
        'q': q,
        'is_filtered': bool(q),
        'query_string': filter_query,
        'page_items': page_items,
        'prev_page_url': prev_page_url,
        'next_page_url': next_page_url,
    }
    return context, lock_form_visible


@perm_required('CN02')
def user_list(request):
    q = clean_search_text(request.GET.get('q'), max_length=255)
    context, _ = _build_account_list_context(
        request,
        q=q,
        raw_page=request.GET.get('page'),
    )
    return render(request, 'accounts/user_list.html', context)


@perm_required('CN02')
def user_create(request):
    back_url = reverse('accounts:user_list')
    form = AccountCreateForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        role_label = ROLE_LABELS.get(d['role'], d['role'])
        with transaction.atomic():
            user = User.objects.create_user(
                username=d['username'],
                email=d['email'],
                password=d['password'],
            )
            d['employee'].user = user
            d['employee'].save(update_fields=['user'])
            group = Group.objects.get(name=d['role'])
            user.groups.add(group)
            log(
                request.user,
                'account.create',
                f'user:{user.pk}',
                f"Tạo tài khoản {user.username}; Nhân viên: {d['employee'].code}; Vai trò: {role_label}",
            )
        messages.success(
            request,
            f"Đã tạo tài khoản {user.username} và liên kết hồ sơ nhân viên {d['employee'].code}.",
        )
        return redirect(back_url)
    return render(
        request,
        'accounts/form.html',
        {'form': form, 'title': 'Tạo tài khoản', 'back_url': back_url},
    )


@perm_required('CN02')
def user_edit(request, pk):
    user = get_object_or_404(User, pk=pk)
    return_query = _build_account_query(request.GET, include_page=True)
    back_url = _account_list_url(return_query)
    current_roles = sorted(get_user_roles(user))
    form = AccountEditForm(
        request.POST or None,
        user=user,
        initial={'email': user.email, 'roles': current_roles},
    )
    if request.method == 'POST' and form.is_valid():
        selected_roles = set(form.cleaned_data['roles'])
        existing_roles = get_user_roles(user)
        if not selected_roles:
            form.add_error('roles', 'Tài khoản phải có ít nhất một vai trò.')
        elif ADMIN in existing_roles and ADMIN not in selected_roles:
            active_admins = (
                User.objects.filter(is_active=True, groups__name=ADMIN)
                .exclude(pk=user.pk)
                .distinct()
                .count()
            )
            active_admins += (
                User.objects.filter(is_active=True, is_superuser=True)
                .exclude(pk=user.pk)
                .count()
            )
            if active_admins == 0:
                form.add_error(
                    'roles',
                    'Không thể gỡ vai trò Quản trị viên của Quản trị viên hoạt động cuối cùng.',
                )
        if not form.errors and request.user.pk == user.pk and selected_roles != existing_roles:
            form.add_error('roles', 'Bạn không thể tự thay đổi vai trò của chính mình.')
        if not form.errors:
            user.email = form.cleaned_data['email']
            user.save(update_fields=['email'])
            user.groups.set([Group.objects.get(name=role) for role in selected_roles])
            role_labels_text = ', '.join(get_role_labels(selected_roles))
            email_display = user.email or '(trống)'
            log(
                request.user,
                'account.update',
                f'user:{user.pk}',
                f'Cập nhật tài khoản {user.username}; Email: {email_display}; Vai trò: {role_labels_text}',
            )
            messages.success(request, f'Đã cập nhật tài khoản {user.username}.')
            return redirect(back_url)
    return render(
        request,
        'accounts/form.html',
        {'form': form, 'title': f'Cập nhật {user.username}', 'back_url': back_url},
    )


@perm_required('CN02')
@require_POST
def user_lock(request, pk):
    user = get_object_or_404(User, pk=pk)
    q = clean_search_text(request.GET.get('q'), max_length=255)
    raw_page = request.GET.get('page')
    return_query = _build_account_query(request.GET, include_page=True)
    list_url = _account_list_url(return_query)
    form = ReasonForm(request.POST, auto_id=f'lock-%s-{user.pk}')
    error_message = ''

    if form.is_valid():
        try:
            lock_account(request.user, user, form.cleaned_data['reason'])
        except BusinessError as exc:
            error_message = str(exc)
            form.add_error('reason', error_message)
            user.refresh_from_db()
        else:
            messages.success(request, f'Đã khóa tài khoản {user.username}.')
            return redirect(list_url)
    else:
        error_message = form.errors['reason'][0]

    if not user.is_active or user.pk == request.user.pk:
        messages.error(request, error_message)
        return redirect(list_url)

    context, lock_form_visible = _build_account_list_context(
        request,
        q=q,
        raw_page=raw_page,
        failed_lock_pk=user.pk,
        failed_lock_form=form,
        pagination_base_url=reverse('accounts:user_list'),
    )
    if not lock_form_visible:
        messages.error(request, error_message)
        return redirect(list_url)
    return render(request, 'accounts/user_list.html', context)


@perm_required('CN02')
@require_POST
def user_unlock(request, pk):
    user = get_object_or_404(User, pk=pk)
    return_query = _build_account_query(request.GET, include_page=True)
    list_url = _account_list_url(return_query)
    if user.is_active:
        messages.warning(request, f'Tài khoản {user.username} đang hoạt động.')
    elif Employee.objects.filter(user=user).exclude(status=Employee.WORKING).exists():
        messages.error(request, 'Nhân viên đã ngừng làm việc, không thể mở khóa.')
    else:
        user.is_active = True
        user.save(update_fields=['is_active'])
        log(request.user, 'account.unlock', f'user:{user.pk}', 'Mở khóa tài khoản')
        messages.success(request, f'Đã mở khóa tài khoản {user.username}.')
    return redirect(list_url)


@perm_required('CN03')
def role_list(request):
    groups = Group.objects.filter(name__in=ALL_ROLES).order_by('name').prefetch_related('user_set')
    groups_by_name = {g.name: g for g in groups}
    superuser_ids = set(User.objects.filter(is_superuser=True).values_list('pk', flat=True))
    role_rows = []
    for r in ALL_ROLES:
        if r not in groups_by_name:
            continue
        group_user_ids = {u.pk for u in groups_by_name[r].user_set.all()}
        if r == ADMIN:
            group_user_ids |= superuser_ids
        role_rows.append({
            'group': groups_by_name[r],
            'name': r,
            'label': ROLE_LABELS.get(r, r),
            'description': ROLE_DESCRIPTIONS.get(r, ''),
            'user_count': len(group_user_ids),
        })
    return render(request, 'accounts/role_list.html', {'groups': groups, 'role_rows': role_rows})


@perm_required('CN03')
def role_permissions(request, role_name):
    if role_name not in ALL_ROLES:
        raise Http404('Không tìm thấy vai trò.')
    from .permissions import ROLE_PERMISSIONS
    codes = sorted(ROLE_PERMISSIONS.get(role_name, set()))
    permission_items = [
        {
            'title': PERMISSION_LABELS[c][0] if c in PERMISSION_LABELS else f'Quyền khác ({c})',
            'description': PERMISSION_LABELS[c][1] if c in PERMISSION_LABELS else 'Quyền được cấu hình bổ sung cho vai trò này.',
        }
        for c in codes
    ]
    return render(request, 'accounts/role_permissions.html', {
        'role': role_name,
        'role_label': ROLE_LABELS.get(role_name, role_name),
        'permissions': codes,
        'permission_items': permission_items,
    })
