"""Views hóa đơn (CN14) và ghi nhận thanh toán (CN16).

Phạm vi dữ liệu (CN14 BF-02): Admin xem/in/xuất toàn bộ hóa đơn và xuất danh
sách; nhân viên bán hàng chỉ xem/in/xuất hóa đơn do mình lập. Phạm vi được kiểm
tra cả khi truy cập trực tiếp một hóa đơn (AF-01). Chỉ nhân viên bán hàng lập
hóa đơn mới được ghi nhận thanh toán cho hóa đơn đó (CN16).
"""

import csv
import logging
from datetime import date, datetime, time, timedelta, timezone as dt_timezone

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.roles import ADMIN, SALES
from apps.common.search import khoa_khop_tu_khoa
from apps.customers.models import KhachHang
from apps.customers.services import DiemError
from apps.inventory.services import KhongDuTonError, TonKhoError

from . import services
from .forms import HoaDonSearchForm, ThanhToanForm
from .helpers import INVOICE_ROLES, get_active_invoice_roles, invoice_scope_queryset, write_csv_row
from .models import HoaDon, PhuongThucThanhToan

logger = logging.getLogger(__name__)
PAGE_SIZE = 20


def _roles(request) -> set[str]:
    return get_active_invoice_roles(request)


def _invoice_scope(request):
    """Queryset hóa đơn trong phạm vi được phép của người dùng hiện tại."""
    return invoice_scope_queryset(request)


def _get_invoice(request, ma_hoa_don) -> HoaDon:
    scope = _invoice_scope(request)
    hoa_don = get_object_or_404(HoaDon.objects.select_related("khach_hang", "nguoi_lap"), pk=ma_hoa_don)
    if not scope.filter(pk=hoa_don.pk).exists():
        raise PermissionDenied("Hóa đơn này nằm ngoài phạm vi bạn được phép xem.")
    return hoa_don


def _can_pay(request, hoa_don: HoaDon) -> bool:
    return SALES in _roles(request) and hoa_don.nguoi_lap_id == request.user.pk and hoa_don.cho_thanh_toan


def _ten_nguoi(user) -> str:
    return (user.get_full_name() or "").strip() or user.get_username()


def _local_datetime_safe(target_date: date, target_time: time) -> datetime | None:
    """Trả về datetime local hoặc None nếu chuyển sang UTC bị tràn miền."""
    naive = datetime.combine(target_date, target_time)
    if not settings.USE_TZ:
        return naive
    aware = timezone.make_aware(naive, timezone.get_current_timezone())
    try:
        aware.astimezone(dt_timezone.utc)
    except OverflowError:
        return None
    return aware


def _filter_invoices(request, queryset):
    form = HoaDonSearchForm(request.GET or None)
    is_filtered = False
    if form.is_bound and form.is_valid():
        data = form.cleaned_data
        if data["q"]:
            keyword = data["q"]
            queryset = queryset.filter(
                Q(ma_hoa_don__icontains=keyword)
                | Q(khach_hang_id__in=khoa_khop_tu_khoa(KhachHang.objects.all(), keyword, "ho_ten"))
                | Q(khach_hang__so_dien_thoai__icontains=keyword.replace(" ", ""))
                | Q(khach_hang__ma_khach_hang__iexact=keyword)
            )
            is_filtered = True
        if data["trang_thai"]:
            queryset = queryset.filter(trang_thai_thanh_toan=data["trang_thai"])
            is_filtered = True
        if data["tu_ngay"]:
            tu_dt = _local_datetime_safe(data["tu_ngay"], time.min)
            if tu_dt is not None:
                queryset = queryset.filter(ngay_lap__gte=tu_dt)
            is_filtered = True
        if data["den_ngay"]:
            if data["den_ngay"] < date.max:
                ngay_sau = _local_datetime_safe(data["den_ngay"] + timedelta(days=1), time.min)
                if ngay_sau is not None:
                    queryset = queryset.filter(ngay_lap__lt=ngay_sau)
            else:
                den_dt = _local_datetime_safe(date.max, time.max)
                if den_dt is not None:
                    queryset = queryset.filter(ngay_lap__lte=den_dt)
            is_filtered = True
    elif form.is_bound:
        queryset = queryset.none()
        is_filtered = True
    return form, queryset, is_filtered


def _csv_response(filename: str):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("﻿")  # BOM để Excel đọc đúng tiếng Việt.
    return response


@login_required
@require_GET
def invoice_list(request):
    scope = _invoice_scope(request)
    form, invoices, is_filtered = _filter_invoices(request, scope)
    is_admin = ADMIN in _roles(request)

    if request.GET.get("export") == "csv":
        if not is_admin:
            raise PermissionDenied("Chỉ Admin được xuất danh sách hóa đơn.")
        response = _csv_response(f"danh_sach_hoa_don_{timezone.localdate():%Y%m%d}.csv")
        writer = csv.writer(response)
        write_csv_row(
            writer,
            ["Mã hóa đơn", "Thời gian lập", "Nhân viên lập", "Khách hàng", "Tổng thanh toán", "Thanh toán", "Chứng từ"],
        )
        for hd in invoices.iterator():
            write_csv_row(writer, [
                hd.ma_hoa_don,
                timezone.localtime(hd.ngay_lap).strftime("%d/%m/%Y %H:%M"),
                _ten_nguoi(hd.nguoi_lap),
                f"{hd.khach_hang.ma_khach_hang} - {hd.khach_hang.ho_ten}" if hd.khach_hang else "Khách lẻ",
                hd.tong_thanh_toan,
                hd.get_trang_thai_thanh_toan_display(),
                hd.get_trang_thai_chung_tu_display(),
            ])
        return response

    page_obj = Paginator(invoices, PAGE_SIZE).get_page(request.GET.get("page"))
    query_params = request.GET.copy()
    query_params.pop("page", None)
    export_params = query_params.copy()
    export_params["export"] = "csv"
    return render(request, "sales/invoice_list.html", {
        "search_form": form,
        "page_obj": page_obj,
        "invoices": page_obj.object_list,
        "is_filtered": is_filtered,
        "is_admin": is_admin,
        "query_string": query_params.urlencode(),
        "export_query": export_params.urlencode(),
    })


@login_required
@require_GET
def invoice_detail(request, ma_hoa_don):
    hoa_don = _get_invoice(request, ma_hoa_don)
    return render(request, "sales/invoice_detail.html", {
        "hoa_don": hoa_don,
        "lines": hoa_don.chi_tiet.all(),
        "thanh_toan": getattr(hoa_don, "thanh_toan", None),
        "diem": hoa_don.lich_su_diem.first(),
        "can_pay": _can_pay(request, hoa_don),
        "nguoi_lap": _ten_nguoi(hoa_don.nguoi_lap),
    })


@login_required
@require_GET
def invoice_print(request, ma_hoa_don):
    """CN14 BF-04: nội dung in lấy từ dữ liệu đã lưu; không thay đổi hóa đơn hay tồn kho."""
    hoa_don = _get_invoice(request, ma_hoa_don)
    return render(request, "sales/invoice_print.html", {
        "hoa_don": hoa_don,
        "lines": hoa_don.chi_tiet.all(),
        "thanh_toan": getattr(hoa_don, "thanh_toan", None),
        "nguoi_lap": _ten_nguoi(hoa_don.nguoi_lap),
        "store_info": hoa_don.thong_tin_mau_in_da_ghi_nhan.strip(),
    })


@login_required
@require_GET
def invoice_export(request, ma_hoa_don):
    """CN14 BF-04: xuất hóa đơn dạng CSV từ dữ liệu đã lưu."""
    hoa_don = _get_invoice(request, ma_hoa_don)
    response = _csv_response(f"{hoa_don.ma_hoa_don}.csv")
    writer = csv.writer(response)
    write_csv_row(writer, ["Mã hóa đơn", hoa_don.ma_hoa_don])
    write_csv_row(writer, ["Thời gian lập", timezone.localtime(hoa_don.ngay_lap).strftime("%d/%m/%Y %H:%M")])
    write_csv_row(writer, ["Nhân viên lập", _ten_nguoi(hoa_don.nguoi_lap)])
    khach = hoa_don.khach_hang
    write_csv_row(writer, ["Khách hàng", f"{khach.ma_khach_hang} - {khach.ho_ten}" if khach else "Khách lẻ"])
    write_csv_row(writer, ["Thanh toán", hoa_don.get_trang_thai_thanh_toan_display()])
    writer.writerow([])
    write_csv_row(writer, ["STT", "Mã sách", "Tên sách", "Số lượng", "Đơn giá", "Thành tiền"])
    for stt, dong in enumerate(hoa_don.chi_tiet.all(), start=1):
        write_csv_row(writer, [stt, dong.sach_id, dong.ten_sach_da_ghi_nhan, dong.so_luong, dong.don_gia_da_ghi_nhan, dong.thanh_tien])
    writer.writerow([])
    write_csv_row(writer, ["Tổng tiền hàng", hoa_don.tong_tien_hang])
    write_csv_row(writer, ["Giảm giá", hoa_don.tong_giam_gia])
    write_csv_row(writer, ["Tổng thanh toán", hoa_don.tong_thanh_toan])
    return response


@login_required
@require_http_methods(["GET", "POST"])
def invoice_payment(request, ma_hoa_don):
    """CN16 BF-01: ghi nhận thanh toán đủ; tích hợp trừ tồn và cộng điểm (S8-T04)."""
    hoa_don = _get_invoice(request, ma_hoa_don)
    if SALES not in _roles(request) or hoa_don.nguoi_lap_id != request.user.pk:
        raise PermissionDenied("Chỉ nhân viên bán hàng lập hóa đơn mới được ghi nhận thanh toán.")
    if hoa_don.da_thanh_toan:
        messages.info(request, f"Hóa đơn {hoa_don.ma_hoa_don} đã được thanh toán.")
        return redirect("sales:invoice_detail", ma_hoa_don=hoa_don.pk)
    if not hoa_don.cho_thanh_toan:
        messages.error(request, f"Hóa đơn đang ở trạng thái “{hoa_don.get_trang_thai_chung_tu_display()}”, không được thanh toán.")
        return redirect("sales:invoice_detail", ma_hoa_don=hoa_don.pk)

    form = ThanhToanForm(request.POST or None, initial={"phuong_thuc": PhuongThucThanhToan.TIEN_MAT})
    con_thieu = 0
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            ket_qua = services.ghi_nhan_thanh_toan(
                ma_hoa_don=hoa_don.pk,
                nguoi_thuc_hien=request.user,
                phuong_thuc=data["phuong_thuc"],
                so_tien_khach_tra=data["so_tien_khach_tra"],
                da_xac_nhan_nhan_tien=data["da_xac_nhan_nhan_tien"],
            )
        except services.HoaDonDaThanhToanError as error:
            messages.info(request, error.message)
            return redirect("sales:invoice_detail", ma_hoa_don=hoa_don.pk)
        except services.SoTienKhongHopLeError as error:
            con_thieu = error.con_thieu
            form.add_error(error.field, error.message)
        except KhongDuTonError as error:
            form.add_error(None, f"{error.message} Thanh toán chưa được ghi nhận, tồn kho giữ nguyên.")
        except (services.HoaDonError, TonKhoError, DiemError) as error:
            form.add_error(None, f"{error.message} Thanh toán chưa được ghi nhận.")
        except DatabaseError:
            logger.exception("Không thể ghi nhận thanh toán cho %s", hoa_don.pk)
            form.add_error(
                None,
                "Thanh toán chưa hoàn tất do lỗi hệ thống. Vui lòng kiểm tra lại trạng thái hóa đơn trước khi thử lại; "
                "không thu thêm tiền của khách.",
            )
        else:
            text = f"Đã thanh toán hóa đơn {hoa_don.ma_hoa_don}."
            if ket_qua.tien_tra_lai:
                text += f" Tiền trả lại khách: {services.format_vnd(ket_qua.tien_tra_lai)}."
            if ket_qua.ghi_chu_diem:
                text += f" {ket_qua.ghi_chu_diem}"
            messages.success(request, text)
            return redirect("sales:invoice_detail", ma_hoa_don=hoa_don.pk)

    return render(request, "sales/invoice_payment.html", {
        "hoa_don": hoa_don,
        "form": form,
        "con_thieu": con_thieu,
        "tien_mat": PhuongThucThanhToan.TIEN_MAT,
        "chuyen_khoan": PhuongThucThanhToan.CHUYEN_KHOAN,
    })

