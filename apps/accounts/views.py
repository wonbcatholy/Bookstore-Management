from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from apps.common.audit import log
from apps.common.exceptions import BusinessError
from apps.staff.models import Employee
from .forms import AccountCreateForm, AccountEditForm, ReasonForm
from .permissions import perm_required
from .roles import ALL_ROLES, ADMIN, INVENTORY, ROLE_LABELS, SALES, get_role_labels, get_user_roles
from .services import lock_account

User=get_user_model()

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

@perm_required('CN02')
def user_list(request):
    users=User.objects.prefetch_related('groups').select_related('employee').order_by('username')
    q=request.GET.get('q','').strip()
    if q: users=users.filter(username__icontains=q) | users.filter(email__icontains=q)
    user_rows=[]
    for u in users:
        role_names={g.name for g in u.groups.all() if g.name in ALL_ROLES}
        if u.is_superuser:
            role_names.add(ADMIN)
        try:
            emp=u.employee
        except Employee.DoesNotExist:
            emp=None
        user_rows.append({
            'user':u,
            'employee':emp,
            'role_labels':get_role_labels(role_names),
            'status_label':'Đang hoạt động' if u.is_active else 'Đã khóa',
            'status_variant':'success' if u.is_active else 'neutral',
        })
    return render(request,'accounts/user_list.html',{'users':users,'user_rows':user_rows,'q':q})

@perm_required('CN02')
def user_create(request):
    form=AccountCreateForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        with transaction.atomic():
            user=User.objects.create_user(username=d['username'],email=d['email'],password=d['password'])
            d['employee'].user=user; d['employee'].save(update_fields=['user'])
            group=Group.objects.get(name=d['role']); user.groups.add(group)
            log(request.user,'account.create',f'user:{user.pk}',f"{user.username}; employee:{d['employee'].code}; role:{d['role']}")
        messages.success(request,'Đã tạo tài khoản và liên kết hồ sơ nhân viên.')
        return redirect('accounts:user_list')
    return render(request,'accounts/form.html',{'form':form,'title':'Tạo tài khoản'})

@perm_required('CN02')
def user_edit(request,pk):
    user=get_object_or_404(User,pk=pk)
    current_roles=sorted(get_user_roles(user))
    form=AccountEditForm(request.POST or None,user=user,initial={'email':user.email,'roles':current_roles})
    if request.method=='POST' and form.is_valid():
        selected_roles=set(form.cleaned_data['roles'])
        if not selected_roles:
            form.add_error('roles','Tài khoản phải có ít nhất một vai trò.')
            return render(request,'accounts/form.html',{'form':form,'title':f'Cập nhật {user.username}'})
        if ADMIN in get_user_roles(user) and ADMIN not in selected_roles:
            active_admins=User.objects.filter(is_active=True, groups__name=ADMIN).exclude(pk=user.pk).distinct().count()
            active_admins += User.objects.filter(is_active=True, is_superuser=True).exclude(pk=user.pk).count()
            if active_admins == 0:
                form.add_error('roles','Không thể gỡ vai trò Quản trị viên của Quản trị viên hoạt động cuối cùng.')
                return render(request,'accounts/form.html',{'form':form,'title':f'Cập nhật {user.username}'})
        if request.user.pk == user.pk and selected_roles != get_user_roles(user):
            form.add_error('roles','Bạn không thể tự thay đổi vai trò của chính mình.')
            return render(request,'accounts/form.html',{'form':form,'title':f'Cập nhật {user.username}'})
        user.email=form.cleaned_data['email']; user.save(update_fields=['email'])
        user.groups.set([Group.objects.get(name=role) for role in selected_roles])
        log(request.user,'account.update',f'user:{user.pk}',f'email/roles updated to {sorted(selected_roles)}')
        messages.success(request,'Đã cập nhật tài khoản.')
        return redirect('accounts:user_list')
    return render(request,'accounts/form.html',{'form':form,'title':f'Cập nhật {user.username}'})

@perm_required('CN02')
@require_POST
def user_lock(request,pk):
    user=get_object_or_404(User,pk=pk); form=ReasonForm(request.POST)
    try:
        if not form.is_valid(): raise BusinessError('Vui lòng nhập lý do khóa.')
        lock_account(request.user,user,form.cleaned_data['reason'])
        messages.success(request,'Đã khóa tài khoản.')
    except BusinessError as exc: messages.error(request,str(exc))
    return redirect('accounts:user_list')

@perm_required('CN02')
@require_POST
def user_unlock(request,pk):
    user=get_object_or_404(User,pk=pk)
    if user.is_active: messages.warning(request,'Tài khoản đang hoạt động.')
    elif Employee.objects.filter(user=user).exclude(status=Employee.WORKING).exists(): messages.error(request,'Nhân viên đã ngừng làm việc, không thể mở khóa.')
    else:
        user.is_active=True; user.save(update_fields=['is_active']); log(request.user,'account.unlock',f'user:{user.pk}','Mở khóa tài khoản')
        messages.success(request,'Đã mở khóa tài khoản.')
    return redirect('accounts:user_list')

@perm_required('CN03')
def role_list(request):
    groups=Group.objects.filter(name__in=ALL_ROLES).order_by('name').prefetch_related('user_set')
    groups_by_name={g.name:g for g in groups}
    superuser_ids=set(User.objects.filter(is_superuser=True).values_list('pk',flat=True))
    role_rows=[]
    for r in ALL_ROLES:
        if r not in groups_by_name:
            continue
        group_user_ids={u.pk for u in groups_by_name[r].user_set.all()}
        if r == ADMIN:
            group_user_ids |= superuser_ids
        role_rows.append({
            'group':groups_by_name[r],
            'name':r,
            'label':ROLE_LABELS.get(r,r),
            'description':ROLE_DESCRIPTIONS.get(r,''),
            'user_count':len(group_user_ids),
        })
    return render(request,'accounts/role_list.html',{'groups':groups,'role_rows':role_rows})

@perm_required('CN03')
def role_permissions(request,role_name):
    if role_name not in ALL_ROLES: raise PermissionDenied
    from .permissions import ROLE_PERMISSIONS
    codes=sorted(ROLE_PERMISSIONS.get(role_name,set()))
    permission_items=[
        {
            'title':PERMISSION_LABELS[c][0] if c in PERMISSION_LABELS else f'Quyền khác ({c})',
            'description':PERMISSION_LABELS[c][1] if c in PERMISSION_LABELS else 'Quyền được cấu hình bổ sung cho vai trò này.',
        }
        for c in codes
    ]
    return render(request,'accounts/role_permissions.html',{
        'role':role_name,
        'role_label':ROLE_LABELS.get(role_name,role_name),
        'permissions':codes,
        'permission_items':permission_items,
    })
