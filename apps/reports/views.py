"""CN18: báo cáo doanh thu, lượng sách bán thuần và tồn kho."""

from datetime import date

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Sum
from django.db.models.functions import Coalesce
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
        raise ValueError("Ngày không hợp lệ.")


@login_required
def report_dashboard(request):
    if ADMIN not in get_user_roles(request.user):
        raise PermissionDenied("Chỉ quản trị viên được xem báo cáo.")

    today = timezone.localdate()
    first_day = today.replace(day=1)
    errors = []
    try:
        start_date = _parse_date(request.GET.get("tu_ngay"), first_day)
        end_date = _parse_date(request.GET.get("den_ngay"), today)
        if start_date > end_date:
            raise ValueError("Ngày bắt đầu lớn hơn ngày kết thúc.")
    except ValueError as exc:
        return render(request, "reports/dashboard.html", {"errors": [str(exc)], "invalid_period": True, "tu_ngay": request.GET.get("tu_ngay", ""), "den_ngay": request.GET.get("den_ngay", "")})

    payments = ThanhToan.objects.filter(
        thoi_diem__date__gte=start_date,
        thoi_diem__date__lte=end_date,
    )
    invoice_ids = payments.values_list("hoa_don_id", flat=True)

    gross_revenue = payments.aggregate(total=Sum("so_tien_thuc_thu"))["total"] or 0
    completed_returns = YeuCauHuyHoanTra.objects.filter(
        ngay_xu_ly__date__range=(start_date, end_date),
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
    ).aggregate(total=Sum(Coalesce("so_luong_thuc_nhan", "so_luong")))["total"] or 0

    sold = dict(ChiTietHoaDon.objects.filter(hoa_don_id__in=invoice_ids).values("sach_id").annotate(n=Sum("so_luong")).values_list("sach_id", "n"))
    returned = dict(ChiTietHoanTra.objects.filter(yeu_cau__in=completed_returns).values("chi_tiet_hoa_don__sach_id").annotate(n=Sum(Coalesce("so_luong_thuc_nhan", "so_luong"))).values_list("chi_tiet_hoa_don__sach_id", "n"))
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
        "sales_rows": [{"book": b, "sold": sold.get(b.pk,0), "returned": returned.get(b.pk,0), "net": sold.get(b.pk,0)-returned.get(b.pk,0)} for b in stocks if b.pk in sold or b.pk in returned],
    }
    return render(request, "reports/dashboard.html", context)
