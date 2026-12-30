"""Queries, validation helpers, permissions, and atomic writes for CN10 import receipts."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
import hashlib
import json
import re

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import DatabaseError, IntegrityError
from django.db.models import Prefetch
from django.utils import timezone

from apps.accounts.roles import ADMIN, INVENTORY
from apps.books.models import Sach
from apps.books.search import (
    EMPTY_FIELD_PLACEHOLDER,
    format_stock,
    format_vnd,
    is_discontinued,
    normalize_search_text,
)
from apps.books.services import (
    MAX_BOOK_PRICE,
    MAX_CODE_GENERATION_ATTEMPTS,
    MAX_REASON_LENGTH,
    SAVE_ERROR_MESSAGE,
    tokens_match,
)
from apps.common.db import giao_dich_ghi
from apps.common.models import record_audit_log
from apps.inventory import services as inventory_services
from apps.inventory.models import (
    ChiTietPhieuNhap,
    NhaCungCap,
    PhieuNhap,
    TrangThaiPhieuNhap,
)
from apps.inventory.supplier_services import (
    is_supplier_active,
    is_supplier_discontinued,
    normalize_optional_text,
)

IMPORT_ALLOWED_ROLES: frozenset[str] = frozenset({ADMIN, INVENTORY})

IMPORT_CODE_PREFIX = "PN"
IMPORT_CODE_MIN_WIDTH = 2
IMPORT_CODE_PATTERN = re.compile(r"^PN([0-9]+)$")

MAX_QUANTITY = 2_147_483_647
MAX_AMOUNT = MAX_BOOK_PRICE
MAX_IMPORT_LINES = 300
MAX_CODE_FILTER_LENGTH = 64
MAX_BOOK_TITLE_FILTER_LENGTH = 255
MAX_CANCEL_REASON_LENGTH = MAX_REASON_LENGTH

AUDIT_OBJECT_IMPORT = "PHIEU_NHAP"
AUDIT_ACTION_CREATE = "TAO"
AUDIT_ACTION_UPDATE = "CAP_NHAT"
AUDIT_ACTION_CONFIRM = "XAC_NHAN"
AUDIT_ACTION_CANCEL = "HUY"

EMPTY_RECEIPTS_MESSAGE = "Chưa có phiếu nhập sách nào."
NO_MATCH_RECEIPTS_MESSAGE = "Không có phiếu nhập phù hợp."
RECEIPT_NOT_FOUND_MESSAGE = "Không tìm thấy phiếu nhập"
RECEIPT_LOAD_ERROR_MESSAGE = "Không thể tải dữ liệu phiếu nhập. Vui lòng thử lại."

NOT_DRAFT_EDIT_MESSAGE = (
    "Chỉ có thể sửa phiếu nhập chưa xác nhận và chưa hủy."
)
CONFIRMED_IMMUTABLE_MESSAGE = (
    "Phiếu nhập đã xác nhận nên không thể sửa hoặc xóa trực tiếp."
)
ALREADY_CONFIRMED_MESSAGE = "Phiếu nhập đã được xác nhận và cập nhật vào kho."
CANCELLED_CONFIRM_MESSAGE = "Phiếu nhập đã hủy nên không thể xác nhận nhập kho."
ALREADY_CANCELLED_MESSAGE = "Phiếu nhập đã được hủy trước đó."
RECEIPT_STALE_MESSAGE = (
    "Thông tin phiếu nhập vừa được cập nhật. "
    "Vui lòng mở lại phiếu nhập để xem thông tin mới nhất."
)

SUPPLIER_NOT_FOUND_ERROR_MESSAGE = "Nhà cung cấp không tồn tại."
SUPPLIER_INACTIVE_ERROR_MESSAGE = (
    "Nhà cung cấp đã ngừng hợp tác. Vui lòng chọn nhà cung cấp đang hợp tác."
)
BOOK_NOT_FOUND_ERROR_MESSAGE = "Sách không tồn tại trong hệ thống."
DUPLICATE_BOOK_ERROR_MESSAGE = (
    "Sách này đã có trong phiếu nhập. Vui lòng chỉnh sửa số lượng ở dòng đã tồn tại."
)
MAX_IMPORT_LINES_ERROR_MESSAGE = (
    f"Mỗi phiếu nhập chỉ được chứa tối đa {MAX_IMPORT_LINES} dòng sách."
)

CONFIRM_INCOMPLETE_PREFIX = "Xác nhận phiếu nhập chưa hoàn tất."
CONFIRM_SUPPLIER_REQUIRED_MESSAGE = (
    "Vui lòng chọn nhà cung cấp trước khi xác nhận phiếu nhập."
)
CONFIRM_SUPPLIER_NOT_FOUND_MESSAGE = (
    "Nhà cung cấp không tồn tại. Hãy chọn nhà cung cấp đang hợp tác trước khi xác nhận."
)
CONFIRM_SUPPLIER_INACTIVE_MESSAGE = (
    "Nhà cung cấp đã ngừng hợp tác. Hãy chọn nhà cung cấp đang hợp tác trước khi xác nhận."
)
CONFIRM_LINES_REQUIRED_MESSAGE = (
    "Phiếu nhập phải có ít nhất một dòng sách trước khi xác nhận."
)
CONFIRM_STALE_REASON_MESSAGE = (
    "Phiếu nhập đã được thay đổi kể từ khi mở trang xác nhận. "
    "Vui lòng xem lại thông tin mới nhất trước khi xác nhận."
)
CONFIRM_STALE_MESSAGE = f"{CONFIRM_INCOMPLETE_PREFIX} {CONFIRM_STALE_REASON_MESSAGE}"
CONFIRM_FAILED_MESSAGE = (
    "Xác nhận phiếu nhập chưa hoàn tất. Không có thay đổi nào được lưu, vui lòng thử lại."
)

INVALID_DATE_FORMAT_MESSAGE = (
    "Vui lòng nhập ngày theo dạng ngày/tháng/năm, ví dụ 25/12/2026."
)
INVALID_DATE_RANGE_MESSAGE = "Vui lòng chọn ngày bắt đầu trước hoặc bằng ngày kết thúc."

STATUS_BADGE_CLASSES: dict[str, str] = {
    TrangThaiPhieuNhap.NHAP: "badge--warning",
    TrangThaiPhieuNhap.DA_XAC_NHAN: "badge--success",
    TrangThaiPhieuNhap.DA_HUY: "badge--neutral",
}

LINES_PREFETCH = Prefetch(
    "chi_tiet",
    queryset=ChiTietPhieuNhap.objects.select_related("ma_sach").order_by("id"),
)


@dataclass(frozen=True)
class ImportLineInput:
    """Validated book receipt line input passed to service write operations."""

    ma_sach: str
    so_luong: int
    don_gia_nhap: int


class ImportReceiptServiceError(Exception):
    """Base domain exception for CN10 import receipt operations."""


class ImportSupplierError(ImportReceiptServiceError):
    """Raised when a receipt references an unknown or disallowed supplier."""


class ImportLinesValidationError(ImportReceiptServiceError):
    """Raised when submitted receipt lines violate domain invariants."""


class ImportReceiptConfirmedError(ImportReceiptServiceError):
    """AF-06: raised when attempting to edit or cancel a confirmed receipt."""


class ImportReceiptNotDraftError(ImportReceiptServiceError):
    """AF-08: raised when attempting a draft-only action on a non-draft receipt."""


class ImportReceiptAlreadyConfirmedError(ImportReceiptServiceError):
    """AF-07: raised when confirming a receipt already confirmed or applied to stock."""


class ImportReceiptAlreadyCancelledError(ImportReceiptServiceError):
    """Raised when cancelling a receipt that is already cancelled."""


class ImportReceiptStaleError(ImportReceiptServiceError):
    """Raised when the draft changed after the edit form was opened."""


class ImportReceiptConfirmStaleError(ImportReceiptStaleError):
    """Raised when the draft changed after the confirmation page was opened."""


class ImportReceiptConfirmValidationError(ImportReceiptServiceError):
    """Raised when a draft fails prerequisites required for confirmation."""


class ImportReceiptConfirmFailedError(ImportReceiptServiceError):
    """Raised when confirmation fails and all database changes are rolled back."""


def can_access_imports(user_roles: set[str]) -> bool:
    """Return True when ``user_roles`` grants full CN10 import-receipt access."""
    return bool(user_roles & IMPORT_ALLOWED_ROLES)


def format_user_display_name(user) -> str:
    """Return linked ``Employee.full_name``, else ``get_full_name()``, else username."""
    if user is None:
        return EMPTY_FIELD_PLACEHOLDER
    try:
        employee = user.employee
    except ObjectDoesNotExist:
        employee = None
    if employee is not None:
        employee_name = (employee.full_name or "").strip()
        if employee_name:
            return employee_name
    full_name = user.get_full_name().strip()
    if full_name:
        return full_name
    return user.get_username()


def get_receipt_supplier_display(receipt: PhieuNhap) -> str:
    """Return the supplier name shown for ``receipt`` (frozen snapshot when confirmed)."""
    if receipt.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN:
        if receipt.ten_nha_cung_cap_da_ghi_nhan:
            return receipt.ten_nha_cung_cap_da_ghi_nhan
    if receipt.ma_nha_cung_cap_id and receipt.ma_nha_cung_cap is not None:
        return receipt.ma_nha_cung_cap.ten_nha_cung_cap
    return EMPTY_FIELD_PLACEHOLDER


def get_status_badge_class(status: str) -> str:
    """Return the shared badge modifier CSS class for ``PhieuNhap.trang_thai``."""
    return STATUS_BADGE_CLASSES.get(status, "badge--neutral")


def format_book_option_label(book: Sach) -> str:
    """Format a book choice label for the import line select control."""
    base = f"{book.ma_sach} – {book.ten_sach}"
    if is_discontinued(book):
        return f"{base} (Ngừng kinh doanh)"
    return base


def get_all_book_choices() -> tuple[list[tuple[str, str]], frozenset[str]]:
    """Return ``(choices, valid_ids)`` for all books including discontinued ones."""
    books = list(
        Sach.objects.only("ma_sach", "ten_sach", "trang_thai_kinh_doanh").order_by(
            "ma_sach"
        )
    )
    choices = [(book.ma_sach, format_book_option_label(book)) for book in books]
    valid_ids = frozenset(book.ma_sach for book in books)
    return choices, valid_ids


def _list_receipt_queryset():
    return PhieuNhap.objects.select_related(
        "ma_nha_cung_cap",
        "nguoi_lap__employee",
    ).order_by("-ngay_tao", "-ma_phieu_nhap")


def _base_receipt_queryset():
    return (
        PhieuNhap.objects.select_related(
            "ma_nha_cung_cap",
            "nguoi_lap__employee",
            "nguoi_huy__employee",
        )
        .prefetch_related(LINES_PREFETCH)
        .order_by("-ngay_tao", "-ma_phieu_nhap")
    )


def get_import_receipt(code: str) -> PhieuNhap | None:
    """Look up a single ``PhieuNhap`` with related header info and lines."""
    return _base_receipt_queryset().filter(pk=code).first()


def format_confirm_incomplete_message(reason: str) -> str:
    """Prefix a confirmation refusal reason with the required incomplete notice."""
    clean = reason.strip()
    if "chưa hoàn tất" in clean.casefold():
        return clean
    return f"{CONFIRM_INCOMPLETE_PREFIX} {clean}"


def _local_day_start_safe(target_date: date) -> datetime | None:
    """Return local midnight for ``target_date``, or ``None`` if UTC conversion overflows."""
    naive = datetime.combine(target_date, time.min)
    if not settings.USE_TZ:
        return naive
    aware = timezone.make_aware(naive, timezone.get_current_timezone())
    try:
        aware.astimezone(dt_timezone.utc)
    except OverflowError:
        return None
    return aware


def _find_receipt_ids_matching_book_title(candidate_queryset, needle: str) -> list[str]:
    """Return sorted receipt PKs matching ``needle`` using only minimal column scans."""
    matching_book_ids = {
        ma_sach
        for ma_sach, ten_sach in Sach.objects.values_list("ma_sach", "ten_sach").iterator(
            chunk_size=1000
        )
        if needle in normalize_search_text(ten_sach)
    }
    matching_receipt_ids: set[str] = set()
    line_rows = (
        ChiTietPhieuNhap.objects.filter(
            ma_phieu_nhap_id__in=candidate_queryset.values("pk")
        )
        .values_list("ma_phieu_nhap_id", "ma_sach_id", "ten_sach_da_ghi_nhan")
        .iterator(chunk_size=1000)
    )
    for receipt_id, book_id, title_snapshot in line_rows:
        if receipt_id in matching_receipt_ids:
            continue
        if book_id in matching_book_ids or needle in normalize_search_text(
            title_snapshot
        ):
            matching_receipt_ids.add(receipt_id)
    return sorted(matching_receipt_ids)


def query_import_receipts(
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    receipt_code: str = "",
    book_title: str = "",
    status: str | Iterable[str] = "",
):
    """Return a queryset of receipts newest-first filtered for the list page.

    ``status`` accepts one status value or several (any of them matches).
    """
    if from_date is not None and to_date is not None and from_date > to_date:
        raise ValueError(INVALID_DATE_RANGE_MESSAGE)

    queryset = _list_receipt_queryset()
    if from_date is not None:
        start_dt = _local_day_start_safe(from_date)
        if start_dt is not None:
            queryset = queryset.filter(ngay_tao__gte=start_dt)
    if to_date is not None and to_date < date.max:
        next_day_start = _local_day_start_safe(to_date + timedelta(days=1))
        if next_day_start is not None:
            queryset = queryset.filter(ngay_tao__lt=next_day_start)

    clean_code = receipt_code.strip()
    if clean_code:
        queryset = queryset.filter(ma_phieu_nhap__icontains=clean_code)

    status_values = [status] if isinstance(status, str) else list(status or ())
    selected_statuses = [value for value in status_values if value in TrangThaiPhieuNhap.values]
    if selected_statuses:
        queryset = queryset.filter(trang_thai__in=selected_statuses)

    clean_title = book_title.strip()
    if not clean_title:
        return queryset

    needle = normalize_search_text(clean_title)
    if not needle:
        return queryset.none()

    matching_ids = _find_receipt_ids_matching_book_title(queryset, needle)
    if not matching_ids:
        return queryset.none()
    return queryset.filter(pk__in=matching_ids)


def compute_receipt_version_token(
    receipt: PhieuNhap,
    lines: Iterable[ChiTietPhieuNhap] | None = None,
) -> str:
    """Return a SHA-256 fingerprint detecting any change to a draft since form load."""
    resolved_lines = (
        list(receipt.chi_tiet.order_by("id")) if lines is None else list(lines)
    )
    payload = json.dumps(
        {
            "ma_phieu_nhap": receipt.ma_phieu_nhap,
            "phien_ban": receipt.phien_ban,
            "trang_thai": receipt.trang_thai,
            "ma_nha_cung_cap": receipt.ma_nha_cung_cap_id,
            "ghi_chu": receipt.ghi_chu,
            "tong_gia_tri": receipt.tong_gia_tri,
            "da_ap_dung_ton_kho": receipt.da_ap_dung_ton_kho,
            "chi_tiet": [
                {
                    "id": line.id,
                    "ma_sach": line.ma_sach_id,
                    "so_luong": line.so_luong,
                    "don_gia_nhap": line.don_gia_nhap,
                    "thanh_tien": line.thanh_tien,
                    "ten_sach_da_ghi_nhan": line.ten_sach_da_ghi_nhan,
                }
                for line in resolved_lines
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_receipt_confirm_token(
    receipt: PhieuNhap,
    lines: Iterable[ChiTietPhieuNhap] | None = None,
    *,
    supplier: NhaCungCap | None = None,
    books_by_id: Mapping[str, Sach] | None = None,
) -> str:
    """Bind a confirmation submission to the exact draft content and titles reviewed."""
    resolved_lines = (
        list(receipt.chi_tiet.select_related("ma_sach").order_by("id"))
        if lines is None
        else list(lines)
    )
    resolved_supplier = (
        supplier
        if supplier is not None
        else (receipt.ma_nha_cung_cap if receipt.ma_nha_cung_cap_id else None)
    )
    live_titles: list[list[str | None]] = []
    for line in resolved_lines:
        if books_by_id is not None:
            book = books_by_id.get(line.ma_sach_id)
        else:
            book = line.ma_sach if line.ma_sach_id else None
        live_titles.append([line.ma_sach_id, book.ten_sach if book is not None else None])

    payload = json.dumps(
        {
            "version": compute_receipt_version_token(receipt, resolved_lines),
            "supplier_name": (
                resolved_supplier.ten_nha_cung_cap
                if resolved_supplier is not None
                else None
            ),
            "live_book_titles": live_titles,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_receipt_snapshot(
    receipt: PhieuNhap,
    lines: Iterable[ChiTietPhieuNhap],
) -> dict:
    """Build a JSON-serializable snapshot of header and lines for ``NhatKyThaoTac``."""
    return {
        "ma_phieu_nhap": receipt.ma_phieu_nhap,
        "ngay_tao": receipt.ngay_tao.isoformat() if receipt.ngay_tao else None,
        "trang_thai": receipt.trang_thai,
        "ma_nha_cung_cap": receipt.ma_nha_cung_cap_id,
        "ten_nha_cung_cap_da_ghi_nhan": receipt.ten_nha_cung_cap_da_ghi_nhan,
        "ghi_chu": receipt.ghi_chu,
        "tong_gia_tri": receipt.tong_gia_tri,
        "ngay_xac_nhan": (
            receipt.ngay_xac_nhan.isoformat() if receipt.ngay_xac_nhan else None
        ),
        "da_ap_dung_ton_kho": receipt.da_ap_dung_ton_kho,
        "thoi_diem_huy": (
            receipt.thoi_diem_huy.isoformat() if receipt.thoi_diem_huy else None
        ),
        "ly_do_huy": receipt.ly_do_huy,
        "nguoi_lap_id": receipt.nguoi_lap_id,
        "nguoi_huy_id": receipt.nguoi_huy_id,
        "chi_tiet": [
            {
                "ma_sach": line.ma_sach_id,
                "ten_sach_da_ghi_nhan": line.ten_sach_da_ghi_nhan,
                "so_luong": line.so_luong,
                "don_gia_nhap": line.don_gia_nhap,
                "thanh_tien": line.thanh_tien,
            }
            for line in lines
        ],
    }


def get_matching_lines_by_receipt(
    receipts: list[PhieuNhap], book_title: str
) -> dict[str, list[dict]]:
    """Return, per receipt on the current page, the lines whose book matches ``book_title``.

    Used by the list when filtering by book title so each receipt row can show
    which matching books it contains, with quantity and import price. Matching
    follows the search rule (current title or recorded title, diacritics-
    insensitive). Confirmed / cancelled receipts display the recorded title,
    drafts the current one (same as the detail page). One query for the page.
    """
    needle = normalize_search_text(book_title or "")
    if not needle or not receipts:
        return {}
    status_by_id = {receipt.pk: receipt.trang_thai for receipt in receipts}
    result: dict[str, list[dict]] = {}
    lines = (
        ChiTietPhieuNhap.objects.filter(ma_phieu_nhap_id__in=list(status_by_id))
        .select_related("ma_sach")
        .only(
            "ma_phieu_nhap_id",
            "ma_sach__ma_sach",
            "ma_sach__ten_sach",
            "so_luong",
            "don_gia_nhap",
            "ten_sach_da_ghi_nhan",
        )
        .order_by("ma_phieu_nhap_id", "id")
    )
    for line in lines:
        live_title = line.ma_sach.ten_sach if line.ma_sach_id else ""
        snapshot = line.ten_sach_da_ghi_nhan or ""
        if needle not in normalize_search_text(live_title) and needle not in normalize_search_text(
            snapshot
        ):
            continue
        is_draft = status_by_id.get(line.ma_phieu_nhap_id) == TrangThaiPhieuNhap.NHAP
        result.setdefault(line.ma_phieu_nhap_id, []).append(
            {
                "book_code": line.ma_sach_id,
                "book_title": (live_title or snapshot) if is_draft else (snapshot or live_title),
                "quantity_display": format_stock(line.so_luong),
                "unit_price_display": format_vnd(line.don_gia_nhap),
            }
        )
    return result


def build_receipt_list_row(receipt: PhieuNhap, *, detail_url: str) -> dict:
    """Build display-ready attributes for a single row of the import receipt list."""
    return {
        "code": receipt.ma_phieu_nhap,
        "supplier_display": get_receipt_supplier_display(receipt),
        "created_at": receipt.ngay_tao,
        "creator_display": format_user_display_name(receipt.nguoi_lap),
        "total_value": receipt.tong_gia_tri,
        "total_display": format_vnd(receipt.tong_gia_tri),
        "status": receipt.trang_thai,
        "status_label": receipt.get_trang_thai_display(),
        "status_badge_class": get_status_badge_class(receipt.trang_thai),
        "detail_url": detail_url,
    }


def build_receipt_detail_display(
    receipt: PhieuNhap,
    lines: list[ChiTietPhieuNhap],
    *,
    include_current_stock: bool = False,
    use_live_book_title: bool = False,
) -> tuple[dict, list[dict]]:
    """Build display dicts for a receipt header and its line items."""
    is_draft = receipt.trang_thai == TrangThaiPhieuNhap.NHAP
    is_confirmed = receipt.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN
    is_cancelled = receipt.trang_thai == TrangThaiPhieuNhap.DA_HUY
    supplier_obj = receipt.ma_nha_cung_cap if receipt.ma_nha_cung_cap_id else None

    line_rows: list[dict] = []
    computed_total = 0
    for line in lines:
        line_total = line.so_luong * line.don_gia_nhap if use_live_book_title else line.thanh_tien
        computed_total += line_total
        book_title = (
            line.ma_sach.ten_sach
            if use_live_book_title and line.ma_sach_id
            else line.ten_sach_da_ghi_nhan
        )
        row = {
            "book_code": line.ma_sach_id,
            "book_title": book_title,
            "quantity": line.so_luong,
            "quantity_display": format_stock(line.so_luong),
            "unit_price": line.don_gia_nhap,
            "unit_price_display": format_vnd(line.don_gia_nhap),
            "line_total": line_total,
            "line_total_display": format_vnd(line_total),
        }
        if include_current_stock:
            stock_qty = inventory_services.lay_so_luong_ton(line.ma_sach_id)
            row["current_stock"] = stock_qty
            row["current_stock_display"] = format_stock(stock_qty)
        line_rows.append(row)

    display_total = computed_total if use_live_book_title else receipt.tong_gia_tri
    header = {
        "code": receipt.ma_phieu_nhap,
        "status": receipt.trang_thai,
        "status_label": receipt.get_trang_thai_display(),
        "status_badge_class": get_status_badge_class(receipt.trang_thai),
        "is_draft": is_draft,
        "is_confirmed": is_confirmed,
        "is_cancelled": is_cancelled,
        "created_at": receipt.ngay_tao,
        "creator_display": format_user_display_name(receipt.nguoi_lap),
        "supplier_code": receipt.ma_nha_cung_cap_id,
        "supplier_display": get_receipt_supplier_display(receipt),
        "supplier_is_discontinued": bool(
            not is_confirmed
            and supplier_obj is not None
            and is_supplier_discontinued(supplier_obj)
        ),
        "note": receipt.ghi_chu,
        "total_value": display_total,
        "total_display": format_vnd(display_total),
        "confirmed_at": receipt.ngay_xac_nhan,
        "cancelled_at": receipt.thoi_diem_huy,
        "cancelled_by_display": (
            format_user_display_name(receipt.nguoi_huy) if receipt.nguoi_huy_id else EMPTY_FIELD_PLACEHOLDER
        ),
        "cancel_reason": receipt.ly_do_huy,
        "line_count": len(line_rows),
    }
    return header, line_rows


def get_confirm_blockers(
    receipt: PhieuNhap,
    lines: list[ChiTietPhieuNhap],
) -> list[str]:
    """Return user-facing blockers preventing confirmation of draft ``receipt``."""
    blockers: list[str] = []
    if not receipt.ma_nha_cung_cap_id:
        blockers.append(CONFIRM_SUPPLIER_REQUIRED_MESSAGE)
    elif receipt.ma_nha_cung_cap is None:
        blockers.append(CONFIRM_SUPPLIER_NOT_FOUND_MESSAGE)
    elif not is_supplier_active(receipt.ma_nha_cung_cap):
        blockers.append(CONFIRM_SUPPLIER_INACTIVE_MESSAGE)

    if not lines:
        blockers.append(CONFIRM_LINES_REQUIRED_MESSAGE)
    else:
        seen_books: set[str] = set()
        total = 0
        for line in lines:
            if line.ma_sach_id in seen_books:
                blockers.append(DUPLICATE_BOOK_ERROR_MESSAGE)
                break
            seen_books.add(line.ma_sach_id)
            if not _is_strict_int(line.so_luong) or line.so_luong <= 0 or line.so_luong > MAX_QUANTITY:
                blockers.append(f"Số lượng của sách {line.ma_sach_id} không hợp lệ.")
                break
            if not _is_strict_int(line.don_gia_nhap) or line.don_gia_nhap < 0 or line.don_gia_nhap > MAX_AMOUNT:
                blockers.append(f"Đơn giá nhập của sách {line.ma_sach_id} không hợp lệ.")
                break
            line_total = line.so_luong * line.don_gia_nhap
            total += line_total
            if line_total > MAX_AMOUNT or total > MAX_AMOUNT:
                blockers.append("Tổng giá trị phiếu nhập vượt quá giới hạn cho phép.")
                break
    return blockers


def generate_next_import_code() -> str:
    """Generate the next ``PN`` code padded to the widest existing width (min 2)."""
    existing_codes = set(
        PhieuNhap.objects.filter(
            ma_phieu_nhap__startswith=IMPORT_CODE_PREFIX
        ).values_list("ma_phieu_nhap", flat=True)
    )
    max_number = 0
    width = IMPORT_CODE_MIN_WIDTH
    for code in existing_codes:
        match = IMPORT_CODE_PATTERN.fullmatch(code)
        if not match:
            continue
        digits = match.group(1)
        if len(digits) > width:
            width = len(digits)
        number = int(digits)
        if number > max_number:
            max_number = number

    next_number = max_number + 1
    candidate = f"{IMPORT_CODE_PREFIX}{next_number:0{width}d}"
    while candidate in existing_codes:
        next_number += 1
        candidate = f"{IMPORT_CODE_PREFIX}{next_number:0{width}d}"
    return candidate


def _is_code_collision(code: str, exc: IntegrityError) -> bool:
    detail = str(exc)
    table_pkey = f"{PhieuNhap._meta.db_table}_pkey"
    return (
        PhieuNhap.objects.filter(pk=code).exists()
        or "ma_phieu_nhap" in detail
        or table_pkey in detail
    )


def _is_strict_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_line_inputs(
    lines: Iterable[ImportLineInput | Mapping],
) -> tuple[list[tuple[str, int, int, int]], int]:
    """Validate integer quantities/prices, uniqueness, and 64-bit VND totals."""
    normalized: list[tuple[str, int, int, int]] = []
    seen_books: set[str] = set()
    grand_total = 0

    for item in lines:
        if len(normalized) >= MAX_IMPORT_LINES:
            raise ImportLinesValidationError(MAX_IMPORT_LINES_ERROR_MESSAGE)
        if isinstance(item, ImportLineInput):
            raw_code = item.ma_sach
            so_luong = item.so_luong
            don_gia_nhap = item.don_gia_nhap
        elif isinstance(item, Mapping):
            raw_code = item.get("ma_sach")
            so_luong = item.get("so_luong")
            don_gia_nhap = item.get("don_gia_nhap")
        else:
            raise ImportLinesValidationError("Vui lòng kiểm tra lại thông tin sách trong phiếu nhập.")

        if not isinstance(raw_code, str) or not raw_code.strip():
            raise ImportLinesValidationError("Vui lòng chọn sách cho mọi dòng nhập.")
        book_code = raw_code.strip()
        if book_code in seen_books:
            raise ImportLinesValidationError(DUPLICATE_BOOK_ERROR_MESSAGE)
        seen_books.add(book_code)

        if not _is_strict_int(so_luong) or so_luong <= 0:
            raise ImportLinesValidationError("Vui lòng nhập số lượng từ 1 trở lên, không nhập số lẻ.")
        if so_luong > MAX_QUANTITY:
            raise ImportLinesValidationError("Số lượng vượt quá giới hạn cho phép.")

        if not _is_strict_int(don_gia_nhap) or don_gia_nhap < 0:
            raise ImportLinesValidationError(
                "Đơn giá nhập phải là số nguyên không âm (VNĐ)."
            )
        if don_gia_nhap > MAX_AMOUNT:
            raise ImportLinesValidationError("Đơn giá nhập vượt quá giới hạn cho phép.")

        line_total = so_luong * don_gia_nhap
        if line_total > MAX_AMOUNT:
            raise ImportLinesValidationError("Thành tiền vượt quá giới hạn cho phép.")

        grand_total += line_total
        if grand_total > MAX_AMOUNT:
            raise ImportLinesValidationError(
                "Tổng giá trị phiếu nhập vượt quá giới hạn cho phép."
            )

        normalized.append((book_code, so_luong, don_gia_nhap, line_total))

    return normalized, grand_total


def _resolve_supplier_for_draft(
    supplier_code: str | None,
    *,
    allowed_existing_code: str | None = None,
) -> NhaCungCap | None:
    clean_code = normalize_optional_text(supplier_code)
    if clean_code is None:
        return None
    supplier = NhaCungCap.objects.filter(pk=clean_code).first()
    if supplier is None:
        raise ImportSupplierError(SUPPLIER_NOT_FOUND_ERROR_MESSAGE)
    if clean_code != allowed_existing_code and not is_supplier_active(supplier):
        raise ImportSupplierError(SUPPLIER_INACTIVE_ERROR_MESSAGE)
    return supplier


def _resolve_books(normalized_lines: list[tuple[str, int, int, int]]) -> dict[str, Sach]:
    book_codes = [entry[0] for entry in normalized_lines]
    if not book_codes:
        return {}
    books_by_id = Sach.objects.in_bulk(book_codes)
    missing = [code for code in book_codes if code not in books_by_id]
    if missing:
        raise ImportLinesValidationError(
            f"{BOOK_NOT_FOUND_ERROR_MESSAGE} ({', '.join(missing)})"
        )
    return books_by_id


def create_import_receipt(
    *,
    user,
    ma_nha_cung_cap: str | None = None,
    ghi_chu: str | None = None,
    lines: Iterable[ImportLineInput | Mapping] = (),
) -> PhieuNhap:
    """Create a draft ``PhieuNhap`` atomically with auto-generated ``PN`` code."""
    clean_note = normalize_optional_text(ghi_chu)
    normalized_lines, grand_total = _validate_line_inputs(lines)

    code = ""
    for attempt in range(MAX_CODE_GENERATION_ATTEMPTS):
        try:
            with giao_dich_ghi(PhieuNhap):
                code = generate_next_import_code()
                supplier = _resolve_supplier_for_draft(ma_nha_cung_cap)
                books_by_id = _resolve_books(normalized_lines)
                receipt = PhieuNhap(
                    ma_phieu_nhap=code,
                    ngay_tao=timezone.now(),
                    trang_thai=TrangThaiPhieuNhap.NHAP,
                    ma_nha_cung_cap=supplier,
                    ghi_chu=clean_note,
                    tong_gia_tri=grand_total,
                    da_ap_dung_ton_kho=False,
                    nguoi_lap=user,
                    phien_ban=1,
                )
                receipt.save(force_insert=True)
                line_objects = [
                    ChiTietPhieuNhap(
                        ma_phieu_nhap=receipt,
                        ma_sach=books_by_id[book_code],
                        so_luong=so_luong,
                        don_gia_nhap=don_gia_nhap,
                        thanh_tien=line_total,
                        ten_sach_da_ghi_nhan=books_by_id[book_code].ten_sach,
                    )
                    for book_code, so_luong, don_gia_nhap, line_total in normalized_lines
                ]
                if line_objects:
                    ChiTietPhieuNhap.objects.bulk_create(line_objects)
                record_audit_log(
                    loai_doi_tuong=AUDIT_OBJECT_IMPORT,
                    ma_doi_tuong=receipt.ma_phieu_nhap,
                    hanh_dong=AUDIT_ACTION_CREATE,
                    du_lieu_truoc=None,
                    du_lieu_sau=build_receipt_snapshot(receipt, line_objects),
                    tai_khoan=user,
                )
                return receipt
        except IntegrityError as exc:
            if attempt + 1 < MAX_CODE_GENERATION_ATTEMPTS and _is_code_collision(
                code, exc
            ):
                continue
            raise

    raise IntegrityError("Không thể sinh mã phiếu nhập duy nhất sau nhiều lần thử.")


def update_import_receipt(
    code: str,
    *,
    user,
    ma_nha_cung_cap: str | None = None,
    ghi_chu: str | None = None,
    lines: Iterable[ImportLineInput | Mapping] = (),
    expected_token: str,
) -> PhieuNhap:
    """Replace a draft receipt's editable header and lines atomically."""
    clean_note = normalize_optional_text(ghi_chu)
    normalized_lines, grand_total = _validate_line_inputs(lines)

    with giao_dich_ghi(PhieuNhap):
        current = PhieuNhap.objects.select_for_update().filter(pk=code).first()
        if current is None:
            raise PhieuNhap.DoesNotExist(f"{RECEIPT_NOT_FOUND_MESSAGE}: {code}.")
        if current.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN:
            raise ImportReceiptConfirmedError(CONFIRMED_IMMUTABLE_MESSAGE)
        if current.trang_thai != TrangThaiPhieuNhap.NHAP:
            raise ImportReceiptNotDraftError(NOT_DRAFT_EDIT_MESSAGE)

        existing_lines = list(
            ChiTietPhieuNhap.objects.select_for_update()
            .filter(ma_phieu_nhap=current)
            .order_by("id")
        )
        current_token = compute_receipt_version_token(current, existing_lines)
        if not tokens_match(current_token, expected_token):
            raise ImportReceiptStaleError(RECEIPT_STALE_MESSAGE)

        supplier = _resolve_supplier_for_draft(
            ma_nha_cung_cap,
            allowed_existing_code=current.ma_nha_cung_cap_id,
        )
        books_by_id = _resolve_books(normalized_lines)

        before_snapshot = build_receipt_snapshot(current, existing_lines)

        ChiTietPhieuNhap.objects.filter(ma_phieu_nhap=current).delete()
        new_lines = [
            ChiTietPhieuNhap(
                ma_phieu_nhap=current,
                ma_sach=books_by_id[book_code],
                so_luong=so_luong,
                don_gia_nhap=don_gia_nhap,
                thanh_tien=line_total,
                ten_sach_da_ghi_nhan=books_by_id[book_code].ten_sach,
            )
            for book_code, so_luong, don_gia_nhap, line_total in normalized_lines
        ]
        if new_lines:
            ChiTietPhieuNhap.objects.bulk_create(new_lines)

        current.ma_nha_cung_cap = supplier
        current.ghi_chu = clean_note
        current.tong_gia_tri = grand_total
        current.phien_ban += 1
        current.save(
            update_fields=[
                "ma_nha_cung_cap",
                "ghi_chu",
                "tong_gia_tri",
                "phien_ban",
            ]
        )

        record_audit_log(
            loai_doi_tuong=AUDIT_OBJECT_IMPORT,
            ma_doi_tuong=current.ma_phieu_nhap,
            hanh_dong=AUDIT_ACTION_UPDATE,
            du_lieu_truoc=before_snapshot,
            du_lieu_sau=build_receipt_snapshot(current, new_lines),
            tai_khoan=user,
        )
        return current


def confirm_import_receipt(code: str, *, user, expected_token: str) -> PhieuNhap:
    """Confirm a draft receipt matching ``expected_token`` and apply stock once."""
    try:
        with giao_dich_ghi(PhieuNhap):
            current = PhieuNhap.objects.select_for_update().filter(pk=code).first()
            if current is None:
                raise PhieuNhap.DoesNotExist(f"{RECEIPT_NOT_FOUND_MESSAGE}: {code}.")
            if (
                current.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN
                or current.da_ap_dung_ton_kho
            ):
                raise ImportReceiptAlreadyConfirmedError(ALREADY_CONFIRMED_MESSAGE)
            if current.trang_thai != TrangThaiPhieuNhap.NHAP:
                raise ImportReceiptNotDraftError(
                    format_confirm_incomplete_message(CANCELLED_CONFIRM_MESSAGE)
                )

            supplier = (
                NhaCungCap.objects.select_for_update()
                .filter(pk=current.ma_nha_cung_cap_id)
                .first()
                if current.ma_nha_cung_cap_id
                else None
            )
            lines = list(
                ChiTietPhieuNhap.objects.select_for_update()
                .filter(ma_phieu_nhap=current)
                .order_by("id")
            )
            books_by_id = (
                Sach.objects.in_bulk([line.ma_sach_id for line in lines])
                if lines
                else {}
            )

            current_token = compute_receipt_confirm_token(
                current,
                lines,
                supplier=supplier,
                books_by_id=books_by_id,
            )
            if not tokens_match(current_token, expected_token):
                raise ImportReceiptConfirmStaleError(CONFIRM_STALE_MESSAGE)

            if not current.ma_nha_cung_cap_id:
                raise ImportReceiptConfirmValidationError(
                    format_confirm_incomplete_message(CONFIRM_SUPPLIER_REQUIRED_MESSAGE)
                )
            if supplier is None:
                raise ImportReceiptConfirmValidationError(
                    format_confirm_incomplete_message(CONFIRM_SUPPLIER_NOT_FOUND_MESSAGE)
                )
            if not is_supplier_active(supplier):
                raise ImportReceiptConfirmValidationError(
                    format_confirm_incomplete_message(CONFIRM_SUPPLIER_INACTIVE_MESSAGE)
                )
            if not lines:
                raise ImportReceiptConfirmValidationError(
                    format_confirm_incomplete_message(CONFIRM_LINES_REQUIRED_MESSAGE)
                )

            seen_books: set[str] = set()
            recomputed: list[tuple[ChiTietPhieuNhap, int, str]] = []
            grand_total = 0

            for line in lines:
                book = books_by_id.get(line.ma_sach_id)
                if book is None:
                    raise ImportReceiptConfirmValidationError(
                        format_confirm_incomplete_message(
                            f"{BOOK_NOT_FOUND_ERROR_MESSAGE} ({line.ma_sach_id})"
                        )
                    )
                if line.ma_sach_id in seen_books:
                    raise ImportReceiptConfirmValidationError(
                        format_confirm_incomplete_message(DUPLICATE_BOOK_ERROR_MESSAGE)
                    )
                seen_books.add(line.ma_sach_id)

                if (
                    not _is_strict_int(line.so_luong)
                    or line.so_luong <= 0
                    or line.so_luong > MAX_QUANTITY
                ):
                    raise ImportReceiptConfirmValidationError(
                        format_confirm_incomplete_message(
                            f"Số lượng của sách {line.ma_sach_id} không hợp lệ."
                        )
                    )
                if (
                    not _is_strict_int(line.don_gia_nhap)
                    or line.don_gia_nhap < 0
                    or line.don_gia_nhap > MAX_AMOUNT
                ):
                    raise ImportReceiptConfirmValidationError(
                        format_confirm_incomplete_message(
                            f"Đơn giá nhập của sách {line.ma_sach_id} không hợp lệ."
                        )
                    )
                line_total = line.so_luong * line.don_gia_nhap
                if line_total > MAX_AMOUNT or grand_total + line_total > MAX_AMOUNT:
                    raise ImportReceiptConfirmValidationError(
                        format_confirm_incomplete_message(
                            "Tổng giá trị phiếu nhập vượt quá giới hạn cho phép."
                        )
                    )
                grand_total += line_total
                recomputed.append((line, line_total, book.ten_sach))

            before_snapshot = build_receipt_snapshot(current, lines)

            for line, line_total, frozen_title in recomputed:
                if (
                    line.thanh_tien != line_total
                    or line.ten_sach_da_ghi_nhan != frozen_title
                ):
                    line.thanh_tien = line_total
                    line.ten_sach_da_ghi_nhan = frozen_title
                    line.save(update_fields=["thanh_tien", "ten_sach_da_ghi_nhan"])

            current.tong_gia_tri = grand_total
            current.ten_nha_cung_cap_da_ghi_nhan = supplier.ten_nha_cung_cap
            current.trang_thai = inventory_services.TRANG_THAI_PHIEU_DA_XAC_NHAN
            current.ngay_xac_nhan = timezone.now()
            current.phien_ban += 1
            current.save(
                update_fields=[
                    "tong_gia_tri",
                    "ten_nha_cung_cap_da_ghi_nhan",
                    "trang_thai",
                    "ngay_xac_nhan",
                    "phien_ban",
                ]
            )

            dong_nhap = [(line.ma_sach_id, line.so_luong) for line in lines]
            inventory_services.ap_dung_phieu_nhap(current, dong_nhap)

            record_audit_log(
                loai_doi_tuong=AUDIT_OBJECT_IMPORT,
                ma_doi_tuong=current.ma_phieu_nhap,
                hanh_dong=AUDIT_ACTION_CONFIRM,
                du_lieu_truoc=before_snapshot,
                du_lieu_sau=build_receipt_snapshot(current, lines),
                tai_khoan=user,
            )
            return current
    except inventory_services.DaApDungTonKhoError as exc:
        raise ImportReceiptAlreadyConfirmedError(ALREADY_CONFIRMED_MESSAGE) from exc
    except inventory_services.TonKhoError as exc:
        raise ImportReceiptConfirmFailedError(
            f"Xác nhận phiếu nhập chưa hoàn tất: {exc.message}"
        ) from exc
    except DatabaseError as exc:
        raise ImportReceiptConfirmFailedError(CONFIRM_FAILED_MESSAGE) from exc


def cancel_import_receipt(code: str, *, reason: str, user) -> PhieuNhap:
    """Cancel a draft receipt atomically, keeping lines and leaving stock untouched."""
    clean_reason = reason.strip()
    if not clean_reason or len(clean_reason) > MAX_CANCEL_REASON_LENGTH:
        raise ValueError("Lý do hủy phiếu không hợp lệ.")

    with giao_dich_ghi(PhieuNhap):
        current = PhieuNhap.objects.select_for_update().filter(pk=code).first()
        if current is None:
            raise PhieuNhap.DoesNotExist(f"{RECEIPT_NOT_FOUND_MESSAGE}: {code}.")
        if current.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN:
            raise ImportReceiptConfirmedError(CONFIRMED_IMMUTABLE_MESSAGE)
        if current.trang_thai != TrangThaiPhieuNhap.NHAP:
            raise ImportReceiptAlreadyCancelledError(ALREADY_CANCELLED_MESSAGE)

        lines = list(
            ChiTietPhieuNhap.objects.filter(ma_phieu_nhap=current).order_by("id")
        )
        before_snapshot = build_receipt_snapshot(current, lines)

        current.trang_thai = TrangThaiPhieuNhap.DA_HUY
        current.thoi_diem_huy = timezone.now()
        current.ly_do_huy = clean_reason
        current.nguoi_huy = user
        current.phien_ban += 1
        current.save(
            update_fields=[
                "trang_thai",
                "thoi_diem_huy",
                "ly_do_huy",
                "nguoi_huy",
                "phien_ban",
            ]
        )

        record_audit_log(
            loai_doi_tuong=AUDIT_OBJECT_IMPORT,
            ma_doi_tuong=current.ma_phieu_nhap,
            hanh_dong=AUDIT_ACTION_CANCEL,
            ly_do=clean_reason,
            du_lieu_truoc=before_snapshot,
            du_lieu_sau=build_receipt_snapshot(current, lines),
            tai_khoan=user,
        )
        return current


__all__ = [
    "ALREADY_CANCELLED_MESSAGE",
    "ALREADY_CONFIRMED_MESSAGE",
    "AUDIT_ACTION_CANCEL",
    "AUDIT_ACTION_CONFIRM",
    "AUDIT_ACTION_CREATE",
    "AUDIT_ACTION_UPDATE",
    "AUDIT_OBJECT_IMPORT",
    "BOOK_NOT_FOUND_ERROR_MESSAGE",
    "CANCELLED_CONFIRM_MESSAGE",
    "CONFIRMED_IMMUTABLE_MESSAGE",
    "CONFIRM_FAILED_MESSAGE",
    "CONFIRM_INCOMPLETE_PREFIX",
    "CONFIRM_LINES_REQUIRED_MESSAGE",
    "CONFIRM_STALE_MESSAGE",
    "CONFIRM_STALE_REASON_MESSAGE",
    "CONFIRM_SUPPLIER_INACTIVE_MESSAGE",
    "CONFIRM_SUPPLIER_NOT_FOUND_MESSAGE",
    "CONFIRM_SUPPLIER_REQUIRED_MESSAGE",
    "DUPLICATE_BOOK_ERROR_MESSAGE",
    "EMPTY_RECEIPTS_MESSAGE",
    "IMPORT_ALLOWED_ROLES",
    "INVALID_DATE_FORMAT_MESSAGE",
    "INVALID_DATE_RANGE_MESSAGE",
    "ImportLineInput",
    "ImportLinesValidationError",
    "ImportReceiptAlreadyCancelledError",
    "ImportReceiptAlreadyConfirmedError",
    "ImportReceiptConfirmFailedError",
    "ImportReceiptConfirmStaleError",
    "ImportReceiptConfirmValidationError",
    "ImportReceiptConfirmedError",
    "ImportReceiptNotDraftError",
    "ImportReceiptServiceError",
    "ImportReceiptStaleError",
    "ImportSupplierError",
    "MAX_AMOUNT",
    "MAX_BOOK_TITLE_FILTER_LENGTH",
    "MAX_CANCEL_REASON_LENGTH",
    "MAX_CODE_FILTER_LENGTH",
    "MAX_IMPORT_LINES",
    "MAX_IMPORT_LINES_ERROR_MESSAGE",
    "MAX_QUANTITY",
    "NOT_DRAFT_EDIT_MESSAGE",
    "NO_MATCH_RECEIPTS_MESSAGE",
    "RECEIPT_LOAD_ERROR_MESSAGE",
    "RECEIPT_NOT_FOUND_MESSAGE",
    "RECEIPT_STALE_MESSAGE",
    "SAVE_ERROR_MESSAGE",
    "SUPPLIER_INACTIVE_ERROR_MESSAGE",
    "SUPPLIER_NOT_FOUND_ERROR_MESSAGE",
    "build_receipt_detail_display",
    "build_receipt_list_row",
    "build_receipt_snapshot",
    "can_access_imports",
    "cancel_import_receipt",
    "compute_receipt_confirm_token",
    "compute_receipt_version_token",
    "confirm_import_receipt",
    "create_import_receipt",
    "format_book_option_label",
    "format_confirm_incomplete_message",
    "format_user_display_name",
    "generate_next_import_code",
    "get_all_book_choices",
    "get_confirm_blockers",
    "get_import_receipt",
    "get_receipt_supplier_display",
    "get_status_badge_class",
    "query_import_receipts",
    "tokens_match",
    "update_import_receipt",
]
