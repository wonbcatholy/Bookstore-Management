"""CN18: báo cáo doanh thu, lượng sách bán thuần và tồn kho."""

from datetime import date

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Sum
from django.shortcuts import render
from django.utils import timezone

from apps.accounts.roles import ADMIN, get_user_roles
from apps.books.models import Sach
from apps.inventory.models import TonKho
from apps.sales.models import (
    ThanhToan,
    ChiTietHoaDon,
    ChiTietHoanTra,
    YeuCauHuyHoanTra,
)


def _parse_date(value, fallback):
    if not value:
        return fallback
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return fallback


@login_required
def report_dashboard(request):
    if ADMIN not in get_user_roles(request.user):
        raise PermissionDenied("Chỉ quản trị viên được xem báo cáo.")

    today = timezone.localdate()
    first_day = today.replace(day=1)
    start_date = _parse_date(request.GET.get("tu_ngay"), first_day)
    end_date = _parse_date(request.GET.get("den_ngay"), today)
    errors = []
    if start_date > end_date:
        start_date, end_date = end_date, start_date
        errors.append("Ngày bắt đầu lớn hơn ngày kết thúc; hệ thống đã đảo hai mốc ngày.")

    payments = ThanhToan.objects.filter(
        thoi_diem__date__gte=start_date,
        thoi_diem__date__lte=end_date,
    )
    invoice_ids = payments.values_list("hoa_don_id", flat=True)

    gross_revenue = payments.aggregate(total=Sum("so_tien_thuc_thu"))["total"] or 0
    completed_returns = YeuCauHuyHoanTra.objects.filter(
        hoa_don_id__in=invoice_ids,
        loai=YeuCauHuyHoanTra.Loai.HOAN_TRA,
        trang_thai=YeuCauHuyHoanTra.TrangThai.HOAN_TAT,
    )
    refunded_amount = completed_returns.aggregate(total=Sum("tien_hoan"))["total"] or 0
    net_revenue = gross_revenue - refunded_amount

    gross_quantity = ChiTietHoaDon.objects.filter(
        hoa_don_id__in=invoice_ids,
    ).aggregate(total=Sum("so_luong"))["total"] or 0
    returned_quantity = ChiTietHoanTra.objects.filter(
        yeu_cau__in=completed_returns,
    ).aggregate(total=Sum("so_luong"))["total"] or 0

    stocks = Sach.objects.select_related("ton_kho").order_by("ten_sach", "ma_sach")
    stock_rows = []
    total_stock = 0
    for book in stocks:
        quantity = book.ton_kho.so_luong_ton if hasattr(book, "ton_kho") else 0
        total_stock += quantity
        stock_rows.append({"book": book, "quantity": quantity})
    page_obj = Paginator(stock_rows, 20).get_page(request.GET.get("page"))

    context = {
        "tu_ngay": start_date.isoformat(),
        "den_ngay": end_date.isoformat(),
        "errors": errors,
        "gross_revenue": gross_revenue,
        "refunded_amount": refunded_amount,
        "net_revenue": net_revenue,
        "gross_quantity": gross_quantity,
        "returned_quantity": returned_quantity,
        "net_quantity": gross_quantity - returned_quantity,
        "total_stock": total_stock,
        "stock_count": len(stock_rows),
        "page_obj": page_obj,
    }
    return render(request, "reports/dashboard.html", context)
