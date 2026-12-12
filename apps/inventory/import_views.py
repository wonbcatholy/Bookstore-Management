"""Views for CN10 – Quản lý phiếu nhập sách."""

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.http import HttpResponseNotAllowed, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse

from apps.common.context_processors import get_request_user_roles
from apps.inventory.import_forms import (
    LINE_FIELD_NAMES,
    LINE_FORMSET_ABSOLUTE_MAX,
    LINE_FORMSET_PREFIX,
    ImportReceiptCancelForm,
    ImportReceiptFilterForm,
    ImportReceiptHeaderForm,
    ImportReceiptLineFormSet,
)
from apps.inventory.import_services import (
    ALREADY_CANCELLED_MESSAGE,
    ALREADY_CONFIRMED_MESSAGE,
    CANCELLED_CONFIRM_MESSAGE,
    CONFIRM_FAILED_MESSAGE,
    CONFIRMED_IMMUTABLE_MESSAGE,
    EMPTY_RECEIPTS_MESSAGE,
    MAX_IMPORT_LINES,
    NO_MATCH_RECEIPTS_MESSAGE,
    NOT_DRAFT_EDIT_MESSAGE,
    RECEIPT_LOAD_ERROR_MESSAGE,
    RECEIPT_NOT_FOUND_MESSAGE,
    RECEIPT_STALE_MESSAGE,
    SAVE_ERROR_MESSAGE,
    ImportLinesValidationError,
    ImportReceiptAlreadyCancelledError,
    ImportReceiptAlreadyConfirmedError,
    ImportReceiptConfirmedError,
    ImportReceiptConfirmFailedError,
    ImportReceiptConfirmStaleError,
    ImportReceiptConfirmValidationError,
    ImportReceiptNotDraftError,
    ImportReceiptStaleError,
    ImportSupplierError,
    build_receipt_detail_display,
    build_receipt_list_row,
    get_matching_lines_by_receipt,
    can_access_imports,
    cancel_import_receipt,
    compute_receipt_confirm_token,
    compute_receipt_version_token,
    confirm_import_receipt,
    create_import_receipt,
    format_confirm_incomplete_message,
    get_all_book_choices,
    get_confirm_blockers,
    get_import_receipt,
    query_import_receipts,
    tokens_match,
    update_import_receipt,
)
from apps.inventory.models import PhieuNhap, TrangThaiPhieuNhap
from apps.inventory.supplier_services import get_active_suppliers
from apps.inventory.supplier_views import (
    _append_query,
    _build_pagination_state,
    _empty_pagination_context,
    _error_messages_list,
)

logger = logging.getLogger(__name__)

_ALLOWED_READ_METHODS = ("GET", "HEAD")
_ALLOWED_WRITE_METHODS = ("GET", "HEAD", "POST")
_FILTER_QUERY_KEYS = ("tu_ngay", "den_ngay", "ma_phieu", "ten_sach", "trang_thai")
_INVALID_MANAGEMENT_FORM_MESSAGE = (
    "Dữ liệu danh sách sách không hợp lệ. Vui lòng thử lại."
)


def _require_import_access(request) -> set[str]:
    user_roles = get_request_user_roles(request)
    if not can_access_imports(user_roles):
        raise PermissionDenied("Bạn không có quyền truy cập chức năng này.")
    return user_roles


def _build_import_query(
    params,
    *,
    include_page: bool = True,
    page_override: int | None = None,
) -> str:
    preserved = QueryDict(mutable=True)
    for key in ("tu_ngay", "den_ngay", "ma_phieu", "ten_sach"):
        value = (params.get(key) or "").strip()
        if value:
            preserved[key] = value
    statuses = [
        value
        for value in dict.fromkeys(params.getlist("trang_thai"))
        if value in TrangThaiPhieuNhap.values
    ]
    if statuses:
        preserved.setlist("trang_thai", statuses)
    if page_override is not None:
        if page_override > 1:
            preserved["page"] = str(page_override)
    elif include_page:
        page = params.get("page")
        if page is not None and page != "":
            preserved["page"] = page
    return preserved.urlencode()


def _import_list_url(query_string: str = "") -> str:
    return _append_query(reverse("inventory:import_list"), query_string)


def _import_detail_url(code: str, query_string: str = "") -> str:
    return _append_query(
        reverse("inventory:import_detail", kwargs={"code": code}),
        query_string,
    )


def _import_action_url(url_name: str, code: str, query_string: str = "") -> str:
    return _append_query(reverse(url_name, kwargs={"code": code}), query_string)


def _render_not_found(request, code: str, back_url: str):
    return render(
        request,
        "inventory/imports/not_found.html",
        {
            "code": code,
            "back_url": back_url,
            "not_found_message": RECEIPT_NOT_FOUND_MESSAGE,
        },
        status=404,
    )


def _initial_lines_for_receipt(lines) -> list[dict[str, str]]:
    if not lines:
        return [{"ma_sach": "", "so_luong": "", "don_gia_nhap": ""}]
    return [
        {
            "ma_sach": line.ma_sach_id,
            "so_luong": str(line.so_luong),
            "don_gia_nhap": str(line.don_gia_nhap),
        }
        for line in lines
    ]


def _compact_formset_post_data(post_data: QueryDict, prefix: str = LINE_FORMSET_PREFIX) -> QueryDict:
    """Drop absent row indices left by removed rows and pack remaining rows densely."""
    total_key = f"{prefix}-TOTAL_FORMS"
    raw_total = (post_data.get(total_key) or "").strip()
    # Length guard first: int() refuses huge digit strings (server error).
    if not raw_total.isdigit() or len(raw_total) > len(str(LINE_FORMSET_ABSOLUTE_MAX)):
        return post_data
    total_forms = int(raw_total)
    if total_forms <= 0 or total_forms > LINE_FORMSET_ABSOLUTE_MAX:
        return post_data

    present_indices = [
        idx
        for idx in range(total_forms)
        if any(f"{prefix}-{idx}-{field}" in post_data for field in LINE_FIELD_NAMES)
    ]
    if len(present_indices) == total_forms:
        return post_data

    compacted = post_data.copy()
    for idx in range(total_forms):
        for field in LINE_FIELD_NAMES:
            compacted.pop(f"{prefix}-{idx}-{field}", None)
    for new_idx, old_idx in enumerate(present_indices):
        for field in LINE_FIELD_NAMES:
            old_key = f"{prefix}-{old_idx}-{field}"
            if old_key in post_data:
                compacted.setlist(
                    f"{prefix}-{new_idx}-{field}",
                    post_data.getlist(old_key),
                )
    compacted[total_key] = str(len(present_indices))
    return compacted


def _build_line_formset(
    *,
    data=None,
    initial: list[dict[str, str]] | None = None,
    book_choices: list[tuple[str, str]],
    valid_book_ids: frozenset[str],
):
    return ImportReceiptLineFormSet(
        data=data,
        initial=initial,
        prefix=LINE_FORMSET_PREFIX,
        form_kwargs={
            "book_choices": book_choices,
            "valid_book_ids": valid_book_ids,
        },
    )


def _messages_from_texts(texts: list[str], level_tag: str = "error") -> list[dict[str, str]]:
    return [{"level_tag": level_tag, "message": text} for text in texts if text]


def _non_draft_edit_message(receipt: PhieuNhap) -> str:
    if receipt.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN:
        return CONFIRMED_IMMUTABLE_MESSAGE
    return NOT_DRAFT_EDIT_MESSAGE


@login_required
def import_list(request):
    _require_import_access(request)
    if request.method not in _ALLOWED_READ_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_READ_METHODS))

    base_list_url = _import_list_url()
    is_submitted = any(key in request.GET for key in _FILTER_QUERY_KEYS)
    form = (
        ImportReceiptFilterForm(data=request.GET)
        if is_submitted
        else ImportReceiptFilterForm()
    )

    rows: list[dict] = []
    pagination_context = _empty_pagination_context()
    show_results = False
    is_filtered = False
    load_error = ""
    item_query = ""

    if not is_submitted or form.is_valid():
        cleaned = form.cleaned_data if is_submitted else {}
        from_date = cleaned.get("tu_ngay")
        to_date = cleaned.get("den_ngay")
        receipt_code = cleaned.get("ma_phieu", "")
        book_title = cleaned.get("ten_sach", "")
        status = cleaned.get("trang_thai") or []
        is_filtered = bool(
            from_date is not None
            or to_date is not None
            or receipt_code
            or book_title
            or status
        )
        filter_query = _build_import_query(request.GET, include_page=False)
        try:
            receipts = query_import_receipts(
                from_date=from_date,
                to_date=to_date,
                receipt_code=receipt_code,
                book_title=book_title,
                status=status,
            )
            page_obj, page_receipts, pagination_context = _build_pagination_state(
                receipts,
                request.GET.get("page"),
                base_url=base_list_url,
                return_query=filter_query,
            )
        except DatabaseError:
            load_error = RECEIPT_LOAD_ERROR_MESSAGE
        else:
            show_results = True
            item_query = _build_import_query(
                request.GET,
                include_page=False,
                page_override=page_obj.number,
            )
            matching_lines = (
                get_matching_lines_by_receipt(list(page_receipts), book_title)
                if book_title
                else {}
            )
            rows = []
            for receipt in page_receipts:
                row = build_receipt_list_row(
                    receipt,
                    detail_url=_import_detail_url(receipt.ma_phieu_nhap, item_query),
                )
                row["matching_lines"] = matching_lines.get(receipt.ma_phieu_nhap, [])
                rows.append(row)

    create_url = _append_query(reverse("inventory:import_create"), item_query)
    non_field_error_messages = _messages_from_texts(list(form.non_field_errors()))

    return render(
        request,
        "inventory/imports/list.html",
        {
            "form": form,
            "non_field_error_messages": non_field_error_messages,
            "rows": rows,
            **pagination_context,
            "show_results": show_results,
            "is_filtered": is_filtered,
            "has_active_filters": is_filtered or bool(form.errors),
            "show_matching_books": bool(show_results and book_title),
            "create_url": create_url,
            "base_list_url": base_list_url,
            "empty_message": (
                NO_MATCH_RECEIPTS_MESSAGE if is_filtered else EMPTY_RECEIPTS_MESSAGE
            ),
            "load_error": load_error,
            "load_error_messages": _error_messages_list(load_error),
        },
    )


@login_required
def import_detail(request, code: str):
    _require_import_access(request)
    if request.method not in _ALLOWED_READ_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_READ_METHODS))

    return_query = _build_import_query(request.GET, include_page=True)
    back_url = _import_list_url(return_query)

    try:
        receipt = get_import_receipt(code)
        if receipt is None:
            return _render_not_found(request, code, back_url)
        lines = list(receipt.chi_tiet.all())
        is_confirmed = receipt.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN
        receipt_display, line_rows = build_receipt_detail_display(
            receipt,
            lines,
            include_current_stock=is_confirmed,
        )
    except DatabaseError:
        return render(
            request,
            "inventory/imports/detail.html",
            {
                "receipt": None,
                "lines": [],
                "edit_url": None,
                "confirm_url": None,
                "cancel_url": None,
                "back_url": back_url,
                "load_error": RECEIPT_LOAD_ERROR_MESSAGE,
                "load_error_messages": _error_messages_list(RECEIPT_LOAD_ERROR_MESSAGE),
            },
        )

    receipt_code = receipt.ma_phieu_nhap
    is_draft = receipt_display["is_draft"]
    return render(
        request,
        "inventory/imports/detail.html",
        {
            "receipt": receipt_display,
            "lines": line_rows,
            "edit_url": (
                _import_action_url("inventory:import_update", receipt_code, return_query)
                if is_draft
                else None
            ),
            "confirm_url": (
                _import_action_url(
                    "inventory:import_confirm", receipt_code, return_query
                )
                if is_draft
                else None
            ),
            "cancel_url": (
                _import_action_url("inventory:import_cancel", receipt_code, return_query)
                if is_draft
                else None
            ),
            "back_url": back_url,
            "load_error": "",
            "load_error_messages": [],
        },
    )


@login_required
def import_create(request):
    _require_import_access(request)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_import_query(request.GET, include_page=True)
    cancel_url = _import_list_url(return_query)
    is_post = request.method == "POST"
    lines_error = ""

    try:
        active_suppliers = list(get_active_suppliers())
        book_choices, valid_book_ids = get_all_book_choices()
    except DatabaseError:
        if is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = RECEIPT_LOAD_ERROR_MESSAGE
        return render(
            request,
            "inventory/imports/form.html",
            {
                "form": None,
                "line_formset": None,
                "receipt": None,
                "is_edit": False,
                "is_stale": False,
                "reopen_url": "",
                "detail_url": "",
                "cancel_url": cancel_url,
                "max_import_lines": MAX_IMPORT_LINES,
                "lines_error_messages": [],
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    post_data = _compact_formset_post_data(request.POST) if is_post else None
    default_initial = [{"ma_sach": "", "so_luong": "", "don_gia_nhap": ""}]
    form = ImportReceiptHeaderForm(
        data=post_data,
        active_suppliers=active_suppliers,
    )
    line_formset = _build_line_formset(
        data=post_data,
        initial=None if is_post else default_initial,
        book_choices=book_choices,
        valid_book_ids=valid_book_ids,
    )

    if is_post:
        if not line_formset.management_form.is_valid():
            lines_error = _INVALID_MANAGEMENT_FORM_MESSAGE
            line_formset = _build_line_formset(
                initial=default_initial,
                book_choices=book_choices,
                valid_book_ids=valid_book_ids,
            )
            form.is_valid()
        else:
            try:
                header_valid = form.is_valid()
                lines_valid = line_formset.is_valid()
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
                header_valid = False
                lines_valid = False

            if header_valid and lines_valid:
                try:
                    created = create_import_receipt(
                        user=request.user,
                        ma_nha_cung_cap=form.cleaned_data["ma_nha_cung_cap"],
                        ghi_chu=form.cleaned_data["ghi_chu"],
                        lines=line_formset.get_line_inputs(),
                    )
                except ImportSupplierError as exc:
                    form.add_error("ma_nha_cung_cap", str(exc))
                except ImportLinesValidationError as exc:
                    lines_error = str(exc)
                except DatabaseError:
                    messages.error(request, SAVE_ERROR_MESSAGE)
                else:
                    messages.success(
                        request, f"Đã lưu phiếu nhập nháp {created.ma_phieu_nhap}."
                    )
                    return redirect(
                        _import_detail_url(created.ma_phieu_nhap, return_query)
                    )

    lines_error_texts = list(line_formset.non_form_errors())
    if lines_error:
        lines_error_texts.insert(0, lines_error)

    return render(
        request,
        "inventory/imports/form.html",
        {
            "form": form,
            "line_formset": line_formset,
            "receipt": None,
            "is_edit": False,
            "is_stale": False,
            "reopen_url": "",
            "detail_url": "",
            "cancel_url": cancel_url,
            "max_import_lines": MAX_IMPORT_LINES,
            "lines_error_messages": _messages_from_texts(lines_error_texts),
            "load_error": "",
            "load_error_messages": [],
        },
    )


@login_required
def import_update(request, code: str):
    _require_import_access(request)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_import_query(request.GET, include_page=True)
    list_back_url = _import_list_url(return_query)
    is_post = request.method == "POST"

    def _render_error(receipt_display=None, *, detail_url: str = "", reopen_url: str = "", is_stale: bool = False):
        if is_stale:
            load_error = RECEIPT_STALE_MESSAGE
        elif is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = RECEIPT_LOAD_ERROR_MESSAGE
        return render(
            request,
            "inventory/imports/form.html",
            {
                "form": None,
                "line_formset": None,
                "receipt": receipt_display,
                "is_edit": True,
                "is_stale": is_stale,
                "reopen_url": reopen_url,
                "detail_url": detail_url,
                "cancel_url": detail_url or list_back_url,
                "max_import_lines": MAX_IMPORT_LINES,
                "lines_error_messages": [],
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    try:
        receipt = get_import_receipt(code)
    except DatabaseError:
        return _render_error()

    if receipt is None:
        return _render_not_found(request, code, list_back_url)

    receipt_code = receipt.ma_phieu_nhap
    detail_url = _import_detail_url(receipt_code, return_query)
    reopen_url = _import_action_url("inventory:import_update", receipt_code, return_query)

    if receipt.trang_thai != TrangThaiPhieuNhap.NHAP:
        messages.error(request, _non_draft_edit_message(receipt))
        return redirect(detail_url)

    lines = list(receipt.chi_tiet.all())
    receipt_display, _ = build_receipt_detail_display(receipt, lines)
    current_token = compute_receipt_version_token(receipt, lines)

    if is_post:
        expected_token = (request.POST.get("version_token") or "").strip()
        if not tokens_match(current_token, expected_token):
            return _render_error(
                receipt_display,
                detail_url=detail_url,
                reopen_url=reopen_url,
                is_stale=True,
            )
    else:
        expected_token = ""

    try:
        active_suppliers = list(get_active_suppliers())
        book_choices, valid_book_ids = get_all_book_choices()
    except DatabaseError:
        return _render_error(receipt_display, detail_url=detail_url)

    post_data = _compact_formset_post_data(request.POST) if is_post else None
    initial_lines = _initial_lines_for_receipt(lines)
    form = ImportReceiptHeaderForm(
        data=post_data,
        instance=receipt,
        version_token=current_token,
        active_suppliers=active_suppliers,
    )
    line_formset = _build_line_formset(
        data=post_data,
        initial=None if is_post else initial_lines,
        book_choices=book_choices,
        valid_book_ids=valid_book_ids,
    )
    lines_error = ""

    if is_post:
        if not line_formset.management_form.is_valid():
            lines_error = _INVALID_MANAGEMENT_FORM_MESSAGE
            line_formset = _build_line_formset(
                initial=initial_lines,
                book_choices=book_choices,
                valid_book_ids=valid_book_ids,
            )
            form.is_valid()
        else:
            try:
                header_valid = form.is_valid()
                lines_valid = line_formset.is_valid()
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
                header_valid = False
                lines_valid = False

            if header_valid and lines_valid:
                try:
                    updated = update_import_receipt(
                        receipt_code,
                        user=request.user,
                        ma_nha_cung_cap=form.cleaned_data["ma_nha_cung_cap"],
                        ghi_chu=form.cleaned_data["ghi_chu"],
                        lines=line_formset.get_line_inputs(),
                        expected_token=expected_token,
                    )
                except PhieuNhap.DoesNotExist:
                    return _render_not_found(request, code, list_back_url)
                except (ImportReceiptConfirmedError, ImportReceiptNotDraftError) as exc:
                    messages.error(request, str(exc))
                    return redirect(detail_url)
                except ImportReceiptStaleError:
                    return _render_error(
                        receipt_display,
                        detail_url=detail_url,
                        reopen_url=reopen_url,
                        is_stale=True,
                    )
                except ImportSupplierError as exc:
                    form.add_error("ma_nha_cung_cap", str(exc))
                except ImportLinesValidationError as exc:
                    lines_error = str(exc)
                except DatabaseError:
                    messages.error(request, SAVE_ERROR_MESSAGE)
                else:
                    messages.success(
                        request, f"Đã cập nhật phiếu nhập nháp {updated.ma_phieu_nhap}."
                    )
                    return redirect(
                        _import_detail_url(updated.ma_phieu_nhap, return_query)
                    )

    lines_error_texts = list(line_formset.non_form_errors())
    if lines_error:
        lines_error_texts.insert(0, lines_error)

    return render(
        request,
        "inventory/imports/form.html",
        {
            "form": form,
            "line_formset": line_formset,
            "receipt": receipt_display,
            "is_edit": True,
            "is_stale": False,
            "reopen_url": reopen_url,
            "detail_url": detail_url,
            "cancel_url": detail_url,
            "max_import_lines": MAX_IMPORT_LINES,
            "lines_error_messages": _messages_from_texts(lines_error_texts),
            "load_error": "",
            "load_error_messages": [],
        },
    )


@login_required
def import_confirm(request, code: str):
    _require_import_access(request)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_import_query(request.GET, include_page=True)
    list_back_url = _import_list_url(return_query)
    is_post = request.method == "POST"

    try:
        receipt = get_import_receipt(code)
    except DatabaseError:
        load_error = CONFIRM_FAILED_MESSAGE if is_post else RECEIPT_LOAD_ERROR_MESSAGE
        return render(
            request,
            "inventory/imports/confirm.html",
            {
                "receipt": None,
                "lines": [],
                "confirm_token": "",
                "blocker_messages": [],
                "can_confirm": False,
                "edit_url": None,
                "cancel_url": list_back_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    if receipt is None:
        return _render_not_found(request, code, list_back_url)

    receipt_code = receipt.ma_phieu_nhap
    detail_url = _import_detail_url(receipt_code, return_query)
    confirm_url = _import_action_url("inventory:import_confirm", receipt_code, return_query)
    edit_url = _import_action_url("inventory:import_update", receipt_code, return_query)

    if (
        receipt.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN
        or receipt.da_ap_dung_ton_kho
    ):
        messages.warning(request, ALREADY_CONFIRMED_MESSAGE)
        return redirect(detail_url)
    if receipt.trang_thai != TrangThaiPhieuNhap.NHAP:
        messages.error(request, format_confirm_incomplete_message(CANCELLED_CONFIRM_MESSAGE))
        return redirect(detail_url)

    action_error = ""
    if is_post:
        expected_token = (request.POST.get("confirm_token") or "").strip()
        try:
            confirmed = confirm_import_receipt(
                receipt_code,
                user=request.user,
                expected_token=expected_token,
            )
        except PhieuNhap.DoesNotExist:
            return _render_not_found(request, code, list_back_url)
        except ImportReceiptAlreadyConfirmedError as exc:
            messages.warning(request, str(exc))
            return redirect(detail_url)
        except ImportReceiptConfirmStaleError as exc:
            messages.error(request, str(exc))
            return redirect(confirm_url)
        except ImportReceiptNotDraftError as exc:
            messages.error(request, str(exc))
            return redirect(detail_url)
        except ImportReceiptConfirmValidationError as exc:
            action_error = str(exc)
        except (ImportReceiptConfirmFailedError, DatabaseError, RuntimeError) as exc:
            logger.exception("Failed to confirm import receipt %s", receipt_code)
            error_text = (
                str(exc)
                if isinstance(exc, ImportReceiptConfirmFailedError)
                else CONFIRM_FAILED_MESSAGE
            )
            messages.error(request, error_text)
            return redirect(detail_url)
        else:
            messages.success(
                request,
                f"Đã xác nhận phiếu nhập {confirmed.ma_phieu_nhap} và cập nhật tồn kho.",
            )
            return redirect(detail_url)

    try:
        fresh_receipt = get_import_receipt(receipt_code) if is_post else receipt
    except DatabaseError:
        messages.error(request, action_error or CONFIRM_FAILED_MESSAGE)
        return redirect(detail_url)

    if fresh_receipt is None:
        return _render_not_found(request, code, list_back_url)

    lines = list(fresh_receipt.chi_tiet.all())
    receipt_display, line_rows = build_receipt_detail_display(
        fresh_receipt,
        lines,
        use_live_book_title=True,
    )
    confirm_token = compute_receipt_confirm_token(fresh_receipt, lines)
    raw_blockers = get_confirm_blockers(fresh_receipt, lines)
    blockers = (
        [action_error] + [msg for msg in raw_blockers if msg not in action_error]
        if action_error
        else raw_blockers
    )

    return render(
        request,
        "inventory/imports/confirm.html",
        {
            "receipt": receipt_display,
            "lines": line_rows,
            "confirm_token": confirm_token,
            "blocker_messages": _messages_from_texts(blockers),
            "can_confirm": not raw_blockers,
            "edit_url": edit_url,
            "cancel_url": detail_url,
            "load_error": "",
            "load_error_messages": [],
        },
    )


@login_required
def import_cancel(request, code: str):
    _require_import_access(request)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_import_query(request.GET, include_page=True)
    list_back_url = _import_list_url(return_query)
    is_post = request.method == "POST"

    try:
        receipt = get_import_receipt(code)
    except DatabaseError:
        if is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = RECEIPT_LOAD_ERROR_MESSAGE
        return render(
            request,
            "inventory/imports/cancel.html",
            {
                "receipt": None,
                "form": None,
                "cancel_url": list_back_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    if receipt is None:
        return _render_not_found(request, code, list_back_url)

    receipt_code = receipt.ma_phieu_nhap
    detail_url = _import_detail_url(receipt_code, return_query)

    if receipt.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN:
        messages.error(request, CONFIRMED_IMMUTABLE_MESSAGE)
        return redirect(detail_url)
    if receipt.trang_thai != TrangThaiPhieuNhap.NHAP:
        messages.warning(request, ALREADY_CANCELLED_MESSAGE)
        return redirect(detail_url)

    form = ImportReceiptCancelForm(data=request.POST if is_post else None)
    if is_post and form.is_valid():
        try:
            cancelled = cancel_import_receipt(
                receipt_code,
                reason=form.cleaned_data["ly_do_huy"],
                user=request.user,
            )
        except PhieuNhap.DoesNotExist:
            return _render_not_found(request, code, list_back_url)
        except ImportReceiptConfirmedError as exc:
            messages.error(request, str(exc))
            return redirect(detail_url)
        except ImportReceiptAlreadyCancelledError as exc:
            messages.warning(request, str(exc))
            return redirect(detail_url)
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
        else:
            messages.success(request, f"Đã hủy phiếu nhập {cancelled.ma_phieu_nhap}.")
            return redirect(detail_url)

    lines = list(receipt.chi_tiet.all())
    receipt_display, _ = build_receipt_detail_display(receipt, lines)
    return render(
        request,
        "inventory/imports/cancel.html",
        {
            "receipt": receipt_display,
            "form": form,
            "cancel_url": detail_url,
            "load_error": "",
            "load_error_messages": [],
        },
    )
