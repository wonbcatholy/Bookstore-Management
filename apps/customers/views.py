"""Views khách hàng (CN12) và khách hàng thân thiết/điểm (CN13)."""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.roles import ADMIN, SALES
from apps.common.context_processors import get_request_user_roles
from apps.common.search import khoa_khop_tu_khoa

from . import services
from .forms import KhachHangForm, KhachHangSearchForm, NgungHoatDongForm
from .models import KhachHang

# SRS CN12/CN13: Admin và nhân viên bán hàng được tra cứu, thêm, xem, cập nhật hồ sơ
# và xem điểm/lịch sử điểm. Ngừng hoạt động, kích hoạt lại, xóa: chỉ Admin.
CUSTOMER_ROLES = frozenset({ADMIN, SALES})
ADMIN_ROLES = frozenset({ADMIN})
PAGE_SIZE = 20


def _roles_required(allowed_roles, message):
    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not (get_request_user_roles(request) & allowed_roles):
                raise PermissionDenied(message)
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


customer_role_required = _roles_required(
    CUSTOMER_ROLES, "Bạn không có quyền truy cập chức năng khách hàng."
)
admin_required = _roles_required(
    ADMIN_ROLES, "Chỉ Admin được thực hiện thao tác này."
)


def _is_admin(request) -> bool:
    return ADMIN in get_request_user_roles(request)


def _search_customers(request, base_queryset):
    """Áp dụng điều kiện tìm kiếm (BF-01) và phân trang; trả về context dùng chung."""
    search_form = KhachHangSearchForm(request.GET or None)
    customers = base_queryset
    is_filtered = False

    if search_form.is_bound and search_form.is_valid():
        keyword = search_form.cleaned_data["q"]
        trang_thai = search_form.cleaned_data["trang_thai"]
        if keyword:
            customers = customers.filter(
                Q(pk__in=khoa_khop_tu_khoa(base_queryset, keyword, "ho_ten"))
                | Q(so_dien_thoai__icontains=keyword.replace(" ", ""))
                | Q(email__icontains=keyword)
                | Q(ma_khach_hang__iexact=keyword)
            )
            is_filtered = True
        if trang_thai:
            customers = customers.filter(trang_thai=trang_thai)
            is_filtered = True
    elif search_form.is_bound:
        customers = base_queryset.none()
        is_filtered = True

    page_obj = Paginator(customers, PAGE_SIZE).get_page(request.GET.get("page"))
    query_params = request.GET.copy()
    query_params.pop("page", None)
    return {
        "search_form": search_form,
        "page_obj": page_obj,
        "customers": page_obj.object_list,
        "is_filtered": is_filtered,
        "query_string": query_params.urlencode(),
    }


# ---------------------------------------------------------------------------
# CN12 – Quản lý khách hàng
# ---------------------------------------------------------------------------


@customer_role_required
def customer_list(request):
    context = _search_customers(request, KhachHang.objects.all())
    return render(request, "customers/customer_list.html", context)


@customer_role_required
def customer_detail(request, ma_khach_hang):
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    is_admin = _is_admin(request)
    context = {
        "customer": customer,
        "is_admin": is_admin,
        "recent_points": customer.lich_su_diem.all()[:5],
        # CN12: lịch sử mua hàng (hóa đơn CN14) chỉ hiển thị cho Admin.
        "recent_invoices": customer.hoa_don.select_related("nguoi_lap")[:10] if is_admin else [],
    }
    return render(request, "customers/customer_detail.html", context)


def _luu_ho_so(form):
    """Lưu hồ sơ; trả ``None`` nếu người khác vừa lưu cùng số điện thoại.

    Biểu mẫu kiểm tra trùng trước khi lưu, nên giữa hai bước đó yêu cầu khác vẫn
    có thể chiếm mất số; ràng buộc UNIQUE chặn lại và lỗi được gắn vào trường.
    """
    try:
        with transaction.atomic():
            return form.save()
    except IntegrityError:
        trung = KhachHang.objects.filter(so_dien_thoai=form.cleaned_data["so_dien_thoai"])
        if not trung.exclude(pk=form.instance.pk).exists():
            raise
        form.add_error("so_dien_thoai", "Số điện thoại đã thuộc về một hồ sơ khách hàng khác.")
        return None


@customer_role_required
def customer_create(request):
    form = KhachHangForm(request.POST or None)
    if request.method == "POST" and form.is_valid() and (customer := _luu_ho_so(form)):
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
    if request.method == "POST" and form.is_valid() and _luu_ho_so(form):
        messages.success(request, f"Đã cập nhật thông tin khách hàng {customer.ma_khach_hang}.")
        return redirect("customers:detail", ma_khach_hang=customer.ma_khach_hang)

    return render(
        request,
        "customers/customer_form.html",
        {"form": form, "customer": customer, "is_create": False},
    )


@admin_required
def customer_deactivate(request, ma_khach_hang):
    """BF-05: Admin ngừng hoạt động hồ sơ, bắt buộc lý do và bước xác nhận."""
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    if not customer.dang_hoat_dong:
        messages.error(request, "Hồ sơ khách hàng đã ở trạng thái ngừng hoạt động.")
        return redirect("customers:detail", ma_khach_hang=customer.pk)

    form = NgungHoatDongForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.ngung_hoat_dong_khach_hang(customer.pk, form.cleaned_data["ly_do"])
        except services.DiemError as exc:
            messages.error(request, exc.message)
        else:
            messages.success(request, f"Đã ngừng hoạt động hồ sơ {customer.ma_khach_hang}. Lịch sử và điểm được giữ nguyên.")
        return redirect("customers:detail", ma_khach_hang=customer.pk)

    return render(
        request,
        "customers/customer_deactivate.html",
        {"customer": customer, "form": form},
    )


@admin_required
@require_POST
def customer_reactivate(request, ma_khach_hang):
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    try:
        services.kich_hoat_lai_khach_hang(customer.pk)
    except services.DiemError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f"Đã kích hoạt lại hồ sơ {customer.ma_khach_hang}.")
    return redirect("customers:detail", ma_khach_hang=customer.pk)


@admin_required
def customer_delete(request, ma_khach_hang):
    """BF-06: Admin xóa hồ sơ chưa có giao dịch/tham chiếu, có bước xác nhận."""
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    if request.method == "POST":
        try:
            services.xoa_khach_hang(customer.pk)
        except services.KhongTheXoaKhachHangError as exc:
            messages.error(request, exc.message)
            return redirect("customers:detail", ma_khach_hang=customer.pk)
        messages.success(request, f"Đã xóa hồ sơ khách hàng {customer.ma_khach_hang} - {customer.ho_ten}.")
        return redirect("customers:list")

    return render(request, "customers/customer_delete.html", {"customer": customer})


# ---------------------------------------------------------------------------
# CN13 – Khách hàng thân thiết và điểm
# ---------------------------------------------------------------------------


@customer_role_required
def loyalty_list(request):
    context = _search_customers(
        request, KhachHang.objects.order_by("-diem_hien_tai", "ma_khach_hang")
    )
    return render(request, "customers/loyalty_list.html", context)


@customer_role_required
def customer_points(request, ma_khach_hang):
    """BF-01 (CN13): điểm hiện tại (chỉ đọc) và lịch sử phát sinh điểm."""
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    page_obj = Paginator(
        customer.lich_su_diem.select_related("tai_khoan"), PAGE_SIZE
    ).get_page(request.GET.get("page"))
    context = {
        "customer": customer,
        "page_obj": page_obj,
        "entries": page_obj.object_list,
    }
    return render(request, "customers/customer_points.html", context)
