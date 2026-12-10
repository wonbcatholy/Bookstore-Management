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
from .roles import ALL_ROLES, ADMIN, get_user_roles
from .services import lock_account

User=get_user_model()

@perm_required('CN02')
def user_list(request):
    users=User.objects.prefetch_related('groups').select_related('employee').order_by('username')
    q=request.GET.get('q','').strip()
    if q: users=users.filter(username__icontains=q) | users.filter(email__icontains=q)
    return render(request,'accounts/user_list.html',{'users':users,'q':q})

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
    current_roles=sorted(get_user_roles(user)) or [ALL_ROLES[0]]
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
                form.add_error('roles','Không thể gỡ vai trò Admin của Admin hoạt động cuối cùng.')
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
    elif not Employee.objects.filter(user=user,status=Employee.WORKING).exists(): messages.error(request,'Nhân viên đã ngừng làm việc, không thể mở khóa.')
    else:
        user.is_active=True; user.save(update_fields=['is_active']); log(request.user,'account.unlock',f'user:{user.pk}','Mở khóa tài khoản')
        messages.success(request,'Đã mở khóa tài khoản.')
    return redirect('accounts:user_list')

@perm_required('CN03')
def role_list(request):
    groups=Group.objects.filter(name__in=ALL_ROLES).order_by('name').prefetch_related('user_set')
    return render(request,'accounts/role_list.html',{'groups':groups})

@perm_required('CN03')
def role_permissions(request,role_name):
    if role_name not in ALL_ROLES: raise PermissionDenied
    from .permissions import ROLE_PERMISSIONS
    return render(request,'accounts/role_permissions.html',{'role':role_name,'permissions':sorted(ROLE_PERMISSIONS.get(role_name,set()))})
