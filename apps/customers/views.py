"""Views khách hàng (CN12) và khách hàng thân thiết/điểm (CN13)."""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.roles import ADMIN, SALES
from apps.common.context_processors import get_request_user_roles
from apps.common.query import (
    append_query,
    clean_choice,
    clean_positive_page,
    clean_search_text,
)
from apps.common.search import khoa_khop_tu_khoa

from . import services
from .forms import KhachHangForm, KhachHangSearchForm, NgungHoatDongForm
from .models import KhachHang, TrangThaiKhachHang

# SRS CN12/CN13: Admin và nhân viên bán hàng được tra cứu, thêm, xem, cập nhật hồ sơ
# và xem điểm/lịch sử điểm. Ngừng hoạt động, kích hoạt lại, xóa: chỉ Admin.
CUSTOMER_ROLES = frozenset({ADMIN, SALES})
ADMIN_ROLES = frozenset({ADMIN})
PAGE_SIZE = 20
CUSTOMER_SOURCE_LOYALTY = "loyalty"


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


def _extract_customer_context(
    params, *, allow_page_fallback: bool = True
) -> dict[str, str]:
    """Extract whitelisted, sanitized return-navigation params for customer views."""
    source = clean_choice(params.get("source"), (CUSTOMER_SOURCE_LOYALTY,))
    from_loyalty = (
        clean_choice(params.get("from"), (CUSTOMER_SOURCE_LOYALTY,))
        if source == CUSTOMER_SOURCE_LOYALTY
        else ""
    )
    keyword = clean_search_text(params.get("q"), max_length=255)
    trang_thai = clean_choice(params.get("trang_thai"), TrangThaiKhachHang.values)
    list_page = clean_positive_page(params.get("list_page"))
    if not list_page and allow_page_fallback:
        list_page = clean_positive_page(params.get("page"))
    return {
        "source": source,
        "from": from_loyalty,
        "q": keyword,
        "trang_thai": trang_thai,
        "list_page": list_page,
    }


def _encode_customer_context(
    ctx: dict[str, str], *, include_from: bool = False
) -> str:
    preserved = QueryDict(mutable=True)
    if ctx["source"]:
        preserved["source"] = ctx["source"]
    if include_from and ctx["from"]:
        preserved["from"] = ctx["from"]
    if ctx["q"]:
        preserved["q"] = ctx["q"]
    if ctx["trang_thai"]:
        preserved["trang_thai"] = ctx["trang_thai"]
    if ctx["list_page"]:
        preserved["list_page"] = ctx["list_page"]
    return preserved.urlencode()


def _customer_list_url(ctx: dict[str, str]) -> str:
    base_url = reverse(
        "customers:loyalty"
        if ctx["source"] == CUSTOMER_SOURCE_LOYALTY
        else "customers:list"
    )
    preserved = QueryDict(mutable=True)
    if ctx["q"]:
        preserved["q"] = ctx["q"]
    if ctx["trang_thai"]:
        preserved["trang_thai"] = ctx["trang_thai"]
    if ctx["list_page"]:
        preserved["page"] = ctx["list_page"]
    return append_query(base_url, preserved.urlencode())


def _customer_detail_url(ma_khach_hang: str, query_string: str = "") -> str:
    return append_query(
        reverse("customers:detail", kwargs={"ma_khach_hang": ma_khach_hang}),
        query_string,
    )


def _customer_action_url(
    url_name: str, ma_khach_hang: str, query_string: str = ""
) -> str:
    return append_query(
        reverse(url_name, kwargs={"ma_khach_hang": ma_khach_hang}),
        query_string,
    )


def _search_customers(request, base_queryset, *, source: str = ""):
    """Áp dụng điều kiện tìm kiếm (BF-01) và phân trang; trả về context dùng chung."""
    search_form = KhachHangSearchForm(request.GET or None)
    customers = base_queryset
    is_filtered = False
    keyword = ""
    trang_thai = ""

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
    page_customers = list(page_obj.object_list)

    filter_params = QueryDict(mutable=True)
    if keyword:
        filter_params["q"] = keyword
    if trang_thai:
        filter_params["trang_thai"] = trang_thai
    query_string = filter_params.urlencode()

    is_loyalty = source == CUSTOMER_SOURCE_LOYALTY
    row_ctx = {
        "source": CUSTOMER_SOURCE_LOYALTY if is_loyalty else "",
        "from": CUSTOMER_SOURCE_LOYALTY if is_loyalty else "",
        "q": keyword,
        "trang_thai": trang_thai,
        "list_page": str(page_obj.number) if page_obj.number > 1 else "",
    }
    detail_query = _encode_customer_context(row_ctx, include_from=False)
    points_query = _encode_customer_context(row_ctx, include_from=True)
    for customer in page_customers:
        customer.detail_url = _customer_detail_url(customer.ma_khach_hang, detail_query)
        customer.update_url = _customer_action_url(
            "customers:update", customer.ma_khach_hang, detail_query
        )
        customer.points_url = _customer_action_url(
            "customers:points", customer.ma_khach_hang, points_query
        )

    return {
        "search_form": search_form,
        "page_obj": page_obj,
        "customers": page_customers,
        "is_filtered": is_filtered,
        "query_string": query_string,
        "create_url": append_query(reverse("customers:create"), detail_query),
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
    nav_ctx = _extract_customer_context(request.GET, allow_page_fallback=True)
    context_query = _encode_customer_context(nav_ctx, include_from=False)
    context = {
        "customer": customer,
        "is_admin": is_admin,
        "recent_points": customer.lich_su_diem.all()[:5],
        # CN12: lịch sử mua hàng (hóa đơn CN14) chỉ hiển thị cho Admin.
        "recent_invoices": customer.hoa_don.select_related("nguoi_lap")[:10] if is_admin else [],
        "list_url": _customer_list_url(nav_ctx),
        "update_url": _customer_action_url(
            "customers:update", customer.ma_khach_hang, context_query
        ),
        "points_url": _customer_action_url(
            "customers:points", customer.ma_khach_hang, context_query
        ),
        "deactivate_url": _customer_action_url(
            "customers:deactivate", customer.ma_khach_hang, context_query
        ),
        "reactivate_url": _customer_action_url(
            "customers:reactivate", customer.ma_khach_hang, context_query
        ),
        "delete_url": _customer_action_url(
            "customers:delete", customer.ma_khach_hang, context_query
        ),
    }
    return render(request, "customers/customer_detail.html", context)


def _luu_ho_so(form):
    """Lưu hồ sơ; trả ``None`` nếu người khác vừa lưu cùng số điện thoại.

    Biểu mẫu kiểm tra trùng trước khi lưu, nên giữa hai bước đó yêu cầu khác vẫn
    có thể chiếm mất số; ràng buộc UNIQUE chặn lại và lỗi được gắn vào trường.
    Khi cập nhật chỉ ghi các trường trên biểu mẫu để không ghi đè điểm hay
    trạng thái mới phát sinh, và báo 404 nếu hồ sơ đã bị xóa giữa chừng.
    """
    adding = form.instance._state.adding
    try:
        with transaction.atomic():
            if adding:
                return form.save()
            customer = form.save(commit=False)
            customer.save(update_fields=("ho_ten", "so_dien_thoai", "email"))
            return customer
    except IntegrityError:
        trung = KhachHang.objects.filter(so_dien_thoai=form.cleaned_data["so_dien_thoai"])
        if not trung.exclude(pk=form.instance.pk).exists():
            raise
        form.add_error("so_dien_thoai", "Số điện thoại đã thuộc về một hồ sơ khách hàng khác.")
        return None
    except DatabaseError as exc:
        if (
            type(exc) is DatabaseError
            and not adding
            and not KhachHang.objects.filter(pk=form.instance.pk).exists()
        ):
            raise Http404("Không tìm thấy khách hàng.") from None
        raise


@customer_role_required
def customer_create(request):
    nav_ctx = _extract_customer_context(request.GET, allow_page_fallback=True)
    nav_ctx["source"] = ""
    nav_ctx["from"] = ""
    context_query = _encode_customer_context(nav_ctx, include_from=False)
    cancel_url = _customer_list_url(nav_ctx)
    form = KhachHangForm(request.POST or None)
    if request.method == "POST" and form.is_valid() and (customer := _luu_ho_so(form)):
        messages.success(
            request,
            f"Đã thêm khách hàng {customer.ma_khach_hang} - {customer.ho_ten}.",
        )
        return redirect(_customer_detail_url(customer.ma_khach_hang, context_query))

    return render(
        request,
        "customers/customer_form.html",
        {"form": form, "is_create": True, "cancel_url": cancel_url},
    )


@customer_role_required
def customer_update(request, ma_khach_hang):
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    nav_ctx = _extract_customer_context(request.GET, allow_page_fallback=True)
    context_query = _encode_customer_context(nav_ctx, include_from=False)
    detail_url = _customer_detail_url(customer.ma_khach_hang, context_query)
    form = KhachHangForm(request.POST or None, instance=customer)
    if request.method == "POST" and form.is_valid() and _luu_ho_so(form):
        messages.success(request, f"Đã cập nhật thông tin khách hàng {customer.ma_khach_hang}.")
        return redirect(detail_url)

    return render(
        request,
        "customers/customer_form.html",
        {"form": form, "customer": customer, "is_create": False, "cancel_url": detail_url},
    )


@admin_required
def customer_deactivate(request, ma_khach_hang):
    """BF-05: Admin ngừng hoạt động hồ sơ, bắt buộc lý do và bước xác nhận."""
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    nav_ctx = _extract_customer_context(request.GET, allow_page_fallback=True)
    context_query = _encode_customer_context(nav_ctx, include_from=False)
    detail_url = _customer_detail_url(customer.pk, context_query)
    if not customer.dang_hoat_dong:
        messages.warning(request, "Hồ sơ khách hàng đã ở trạng thái ngừng hoạt động.")
        return redirect(detail_url)

    form = NgungHoatDongForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.ngung_hoat_dong_khach_hang(customer.pk, form.cleaned_data["ly_do"])
        except services.TrangThaiKhongPhuHopError as exc:
            messages.warning(request, exc.message)
        except services.DiemError as exc:
            messages.error(request, exc.message)
        else:
            messages.success(request, f"Đã ngừng hoạt động hồ sơ {customer.ma_khach_hang}. Lịch sử và điểm được giữ nguyên.")
        return redirect(detail_url)

    return render(
        request,
        "customers/customer_deactivate.html",
        {"customer": customer, "form": form, "cancel_url": detail_url},
    )


@admin_required
@require_POST
def customer_reactivate(request, ma_khach_hang):
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    nav_ctx = _extract_customer_context(request.GET, allow_page_fallback=True)
    context_query = _encode_customer_context(nav_ctx, include_from=False)
    detail_url = _customer_detail_url(customer.pk, context_query)
    try:
        services.kich_hoat_lai_khach_hang(customer.pk)
    except services.TrangThaiKhongPhuHopError as exc:
        messages.warning(request, exc.message)
    except services.DiemError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f"Đã kích hoạt lại hồ sơ {customer.ma_khach_hang}.")
    return redirect(detail_url)


@admin_required
def customer_delete(request, ma_khach_hang):
    """BF-06: Admin xóa hồ sơ chưa có giao dịch/tham chiếu, có bước xác nhận."""
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    nav_ctx = _extract_customer_context(request.GET, allow_page_fallback=True)
    context_query = _encode_customer_context(nav_ctx, include_from=False)
    detail_url = _customer_detail_url(customer.pk, context_query)
    list_url = _customer_list_url(nav_ctx)
    if request.method == "POST":
        try:
            services.xoa_khach_hang(customer.pk)
        except services.KhongTheXoaKhachHangError as exc:
            messages.error(request, exc.message)
            return redirect(detail_url)
        messages.success(request, f"Đã xóa hồ sơ khách hàng {customer.ma_khach_hang} - {customer.ho_ten}.")
        return redirect(list_url)

    return render(
        request,
        "customers/customer_delete.html",
        {"customer": customer, "cancel_url": detail_url},
    )


# ---------------------------------------------------------------------------
# CN13 – Khách hàng thân thiết và điểm
# ---------------------------------------------------------------------------


@customer_role_required
def loyalty_list(request):
    context = _search_customers(
        request,
        KhachHang.objects.order_by("-diem_hien_tai", "ma_khach_hang"),
        source=CUSTOMER_SOURCE_LOYALTY,
    )
    return render(request, "customers/loyalty_list.html", context)


@customer_role_required
def customer_points(request, ma_khach_hang):
    """BF-01 (CN13): điểm hiện tại (chỉ đọc) và lịch sử phát sinh điểm."""
    customer = get_object_or_404(KhachHang, pk=ma_khach_hang)
    nav_ctx = _extract_customer_context(request.GET, allow_page_fallback=False)
    detail_query = _encode_customer_context(nav_ctx, include_from=False)
    pagination_query = _encode_customer_context(nav_ctx, include_from=True)
    page_obj = Paginator(
        customer.lich_su_diem.select_related("tai_khoan"), PAGE_SIZE
    ).get_page(request.GET.get("page"))
    context = {
        "customer": customer,
        "page_obj": page_obj,
        "entries": page_obj.object_list,
        "query_string": pagination_query,
        "detail_url": _customer_detail_url(customer.ma_khach_hang, detail_query),
        "list_url": (
            _customer_list_url(nav_ctx)
            if nav_ctx["from"] == CUSTOMER_SOURCE_LOYALTY
            else None
        ),
    }
    return render(request, "customers/customer_points.html", context)
