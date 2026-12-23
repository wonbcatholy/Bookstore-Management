"""Views tồn kho (CN11): tra cứu số lượng tồn, chỉ đọc."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.models import Sach, TrangThaiKinhDoanh
from apps.common.context_processors import get_request_user_roles
from apps.common.search import khoa_khop_tu_khoa

from .forms import TonKhoSearchForm
from .models import TonKho

# SRS CN11: Admin, nhân viên kho và nhân viên bán hàng được xem tồn.
STOCK_VIEW_ROLES = frozenset({ADMIN, INVENTORY, SALES})
PAGE_SIZE = 20


@login_required
def stock_list(request):
    if not (get_request_user_roles(request) & STOCK_VIEW_ROLES):
        raise PermissionDenied("Bạn không có quyền xem tồn kho.")

    search_form = TonKhoSearchForm(request.GET or None)
    books = Sach.objects.select_related("ton_kho").order_by("ma_sach")
    is_filtered = False

    if search_form.is_bound and search_form.is_valid():
        data = search_form.cleaned_data
        if data["q"]:
            books = books.filter(
                Q(ma_sach__icontains=data["q"])
                | Q(pk__in=khoa_khop_tu_khoa(Sach.objects.all(), data["q"], "ten_sach"))
                | Q(isbn__icontains=data["q"].replace("-", ""))
            )
            is_filtered = True
        if data["trang_thai_kinh_doanh"]:
            books = books.filter(trang_thai_kinh_doanh=data["trang_thai_kinh_doanh"])
            is_filtered = True
        if data["tinh_trang_ton"] == "het_hang":
            books = books.filter(Q(ton_kho__isnull=True) | Q(ton_kho__so_luong_ton=0))
            is_filtered = True
        elif data["tinh_trang_ton"] == "con_hang":
            books = books.filter(ton_kho__so_luong_ton__gt=0)
            is_filtered = True
    elif search_form.is_bound:
        books = Sach.objects.none()
        is_filtered = True

    page_obj = Paginator(books, PAGE_SIZE).get_page(request.GET.get("page"))
    page_books = list(page_obj.object_list)
    for book in page_books:
        book.business_status_is_active = (
            book.trang_thai_kinh_doanh == TrangThaiKinhDoanh.DANG_KINH_DOANH
        )
        try:
            book.stock_quantity = book.ton_kho.so_luong_ton
        except TonKho.DoesNotExist:
            book.stock_quantity = 0
    query_params = request.GET.copy()
    query_params.pop("page", None)

    context = {
        "search_form": search_form,
        "page_obj": page_obj,
        "books": page_books,
        "is_filtered": is_filtered,
        "query_string": query_params.urlencode(),
    }
    return render(request, "inventory/stock_list.html", context)
