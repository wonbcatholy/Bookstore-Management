"""Views quản lý khách hàng (CN12): danh sách, tìm kiếm, xem, thêm, cập nhật."""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.roles import ADMIN, SALES
from apps.common.context_processors import get_request_user_roles

from .forms import KhachHangForm, KhachHangSearchForm
from .models import KhachHang

# SRS CN12: Admin và nhân viên bán hàng được tra cứu, thêm, xem, cập nhật hồ sơ.
CUSTOMER_ROLES = frozenset({ADMIN, SALES})
PAGE_SIZE = 20


def customer_role_required(view_func):
    """Yêu cầu đăng nhập và có vai trò Admin hoặc Nhân viên bán hàng."""

    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not (get_request_user_roles(request) & CUSTOMER_ROLES):
            raise PermissionDenied("Bạn không có quyền truy cập chức năng khách hàng.")
        return view_func(request, *args, **kwargs)

    return _wrapped


@customer_role_required
def customer_list(request):
    search_form = KhachHangSearchForm(request.GET or None)
    customers = KhachHang.objects.all()
    is_filtered = False

    if search_form.is_bound and search_form.is_valid():
        keyword = search_form.cleaned_data["q"]
        trang_thai = search_form.cleaned_data["trang_thai"]
        if keyword:
            customers = customers.filter(
                Q(ho_ten__icontains=keyword)
                | Q(so_dien_thoai__icontains=keyword.replace(" ", ""))
                | Q(email__icontains=keyword)
                | Q(ma_khach_hang__iexact=keyword)
            )
            is_filtered = True
        if trang_thai:
            customers = customers.filter(trang_thai=trang_thai)
            is_filtered = True
    elif search_form.is_bound:
        customers = KhachHang.objects.none()
        is_filtered = True

    page_obj = Paginator(customers, PAGE_SIZE).get_page(request.GET.get("page"))
    query_params = request.GET.copy()
    query_params.pop("page", None)

    context = {
        "search_form": search_form,
        "page_obj": page_obj,
        "customers": page_obj.object_list,
        "is_filtered": is_filtered,
        "query_string": query_params.urlencode(),
    }
    return render(request, "customers/customer_list.html", context)


@customer_role_required
def customer_detail(request, ma_khach_hang):
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    return render(request, "customers/customer_detail.html", {"customer": customer})


@customer_role_required
def customer_create(request):
    form = KhachHangForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        customer = form.save()
        messages.success(
            request,
            f"Đã thêm khách hàng {customer.ma_khach_hang} - {customer.ho_ten}.",
        )
        return redirect("customers:detail", ma_khach_hang=customer.ma_khach_hang)

    return render(
        request,
        "customers/customer_form.html",
        {"form": form, "is_create": True},
    )


@customer_role_required
def customer_update(request, ma_khach_hang):
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    form = KhachHangForm(request.POST or None, instance=customer)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Đã cập nhật thông tin khách hàng {customer.ma_khach_hang}.")
        return redirect("customers:detail", ma_khach_hang=customer.ma_khach_hang)

    return render(
        request,
        "customers/customer_form.html",
        {"form": form, "customer": customer, "is_create": False},
    )
