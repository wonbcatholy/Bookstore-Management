"""Views for CN09 – Quản lý nhà cung cấp."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db import DatabaseError
from django.http import HttpResponseNotAllowed, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse

from apps.common.context_processors import get_request_user_roles
from apps.inventory.models import NhaCungCap, TrangThaiHopTac
from apps.inventory.supplier_forms import (
    SupplierFilterForm,
    SupplierForm,
    SupplierStatusChangeForm,
)
from apps.inventory.supplier_services import (
    ALREADY_ACTIVE_MESSAGE,
    ALREADY_DISCONTINUED_MESSAGE,
    AUDIT_ACTION_DISCONTINUE,
    CREATE_SUCCESS_MESSAGE,
    DELETE_BLOCKED_MESSAGE,
    DELETE_SUCCESS_MESSAGE,
    DISCONTINUE_SUCCESS_MESSAGE,
    EMPTY_SUPPLIER_MESSAGE,
    NO_MATCH_SUPPLIER_MESSAGE,
    REACTIVATE_SUCCESS_MESSAGE,
    SAVE_ERROR_MESSAGE,
    STATUS_AUDIT_ACTION_LABELS,
    SUPPLIER_ADDRESS_PREVIEW_LENGTH,
    SUPPLIER_LOAD_ERROR_MESSAGE,
    SUPPLIER_NOT_FOUND_MESSAGE,
    SUPPLIER_STALE_MESSAGE,
    UPDATE_SUCCESS_MESSAGE,
    DuplicateTaxCodeError,
    SupplierDeleteBlockedError,
    SupplierDeleteStaleError,
    SupplierInvalidStatusTransitionError,
    SupplierStaleError,
    TaxCodeLockedError,
    build_supplier_display,
    can_manage_suppliers,
    can_view_suppliers,
    compute_supplier_delete_token,
    compute_supplier_identity_token,
    create_supplier,
    delete_supplier,
    discontinue_supplier,
    format_audit_actor,
    get_latest_status_log,
    get_supplier,
    get_supplier_reference_blockers,
    has_business_references,
    is_supplier_discontinued,
    query_suppliers,
    reactivate_supplier,
    tokens_match,
    update_supplier,
)

SUPPLIER_PAGE_SIZE = 20
_ALLOWED_READ_METHODS = ("GET", "HEAD")
_ALLOWED_WRITE_METHODS = ("GET", "HEAD", "POST")


def _require_supplier_view_access(request) -> set[str]:
    user_roles = get_request_user_roles(request)
    if not can_view_suppliers(user_roles):
        raise PermissionDenied("Bạn không có quyền truy cập chức năng này.")
    return user_roles


def _require_supplier_manage_access(request) -> set[str]:
    user_roles = _require_supplier_view_access(request)
    if not can_manage_suppliers(user_roles):
        raise PermissionDenied("Bạn không có quyền chỉnh sửa nhà cung cấp.")
    return user_roles


def _error_messages_list(message_text: str) -> list[dict[str, str]]:
    if not message_text:
        return []
    return [{"level_tag": "error", "message": message_text}]


def _build_supplier_query(
    params,
    *,
    include_page: bool = True,
    page_override: int | None = None,
) -> str:
    preserved = QueryDict(mutable=True)
    keyword = (params.get("q") or "").strip()
    if keyword:
        preserved["q"] = keyword
    status = params.get("trang_thai")
    if status in TrangThaiHopTac.values:
        preserved["trang_thai"] = status
    if page_override is not None:
        if page_override > 1:
            preserved["page"] = str(page_override)
    elif include_page:
        page = params.get("page")
        if page is not None and page != "":
            preserved["page"] = page
    return preserved.urlencode()


def _append_query(url: str, query_string: str) -> str:
    return f"{url}?{query_string}" if query_string else url


def _supplier_list_url(query_string: str = "") -> str:
    return _append_query(reverse("inventory:supplier_list"), query_string)


def _supplier_detail_url(code: str, query_string: str = "") -> str:
    return _append_query(
        reverse("inventory:supplier_detail", kwargs={"code": code}),
        query_string,
    )


def _supplier_action_url(url_name: str, code: str, query_string: str = "") -> str:
    return _append_query(reverse(url_name, kwargs={"code": code}), query_string)


def _build_page_url(base_url: str, return_query: str, page_number: int) -> str:
    params = QueryDict(return_query, mutable=True)
    params["page"] = str(page_number)
    return f"{base_url}?{params.urlencode()}"


def _empty_pagination_context() -> dict:
    return {
        "page_obj": None,
        "prev_page_url": None,
        "next_page_url": None,
        "page_items": [],
        "result_count": 0,
    }


def _paginate_items(items, raw_page, page_size: int):
    paginator = Paginator(items, page_size)
    if raw_page in (None, ""):
        return paginator.page(1)
    try:
        page_number = paginator.validate_number(raw_page)
    except PageNotAnInteger:
        page_number = 1
    except EmptyPage:
        try:
            numeric_page = int(str(raw_page).strip())
        except (TypeError, ValueError, OverflowError):
            numeric_page = 1
        page_number = 1 if numeric_page < 1 else paginator.num_pages
    return paginator.page(page_number)


def _build_pagination_state(
    items, raw_page, *, base_url: str, return_query: str
) -> tuple[object, list, dict]:
    page_obj = _paginate_items(items, raw_page, SUPPLIER_PAGE_SIZE)
    page_rows = list(page_obj.object_list)
    prev_page_url = None
    next_page_url = None
    page_items: list[dict] = []

    if page_obj.paginator.num_pages > 1:
        if page_obj.has_previous():
            prev_page_url = _build_page_url(
                base_url, return_query, page_obj.previous_page_number()
            )
        if page_obj.has_next():
            next_page_url = _build_page_url(
                base_url, return_query, page_obj.next_page_number()
            )
        ellipsis = page_obj.paginator.ELLIPSIS
        for entry in page_obj.paginator.get_elided_page_range(
            page_obj.number, on_each_side=2, on_ends=1
        ):
            if entry == ellipsis:
                page_items.append({"is_ellipsis": True, "label": str(ellipsis)})
            else:
                page_num = int(entry)
                page_items.append(
                    {
                        "is_ellipsis": False,
                        "number": page_num,
                        "label": str(page_num),
                        "url": _build_page_url(base_url, return_query, page_num),
                        "is_current": page_num == page_obj.number,
                    }
                )

    pagination_context = {
        "page_obj": page_obj,
        "prev_page_url": prev_page_url,
        "next_page_url": next_page_url,
        "page_items": page_items,
        "result_count": page_obj.paginator.count,
    }
    return page_obj, page_rows, pagination_context


def _render_not_found(request, code: str, back_url: str):
    return render(
        request,
        "inventory/suppliers/not_found.html",
        {
            "code": code,
            "back_url": back_url,
            "not_found_message": SUPPLIER_NOT_FOUND_MESSAGE,
        },
        status=404,
    )


def _build_latest_log_display(latest_log) -> dict | None:
    if latest_log is None:
        return None
    return {
        "action": latest_log.hanh_dong,
        "action_label": STATUS_AUDIT_ACTION_LABELS.get(
            latest_log.hanh_dong, latest_log.hanh_dong
        ),
        "is_discontinued": latest_log.hanh_dong == AUDIT_ACTION_DISCONTINUE,
        "reason": latest_log.ly_do or "",
        "actor": format_audit_actor(latest_log.tai_khoan),
        "timestamp": latest_log.thoi_diem,
    }


@login_required
def supplier_list(request):
    user_roles = _require_supplier_view_access(request)
    if request.method not in _ALLOWED_READ_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_READ_METHODS))

    can_manage = can_manage_suppliers(user_roles)
    base_list_url = _supplier_list_url()
    is_submitted = "q" in request.GET or "trang_thai" in request.GET
    form = SupplierFilterForm(data=request.GET) if is_submitted else SupplierFilterForm()

    rows: list[dict] = []
    pagination_context = _empty_pagination_context()
    show_results = False
    is_filtered = False
    load_error = ""
    item_query = ""

    if not is_submitted or form.is_valid():
        keyword = form.cleaned_data.get("q", "") if is_submitted else ""
        status = form.cleaned_data.get("trang_thai", "") if is_submitted else ""
        is_filtered = bool(keyword or status)
        filter_query = _build_supplier_query(request.GET, include_page=False)
        try:
            suppliers = query_suppliers(keyword=keyword, status=status)
            page_obj, page_suppliers, pagination_context = _build_pagination_state(
                suppliers,
                request.GET.get("page"),
                base_url=base_list_url,
                return_query=filter_query,
            )
        except DatabaseError:
            load_error = SUPPLIER_LOAD_ERROR_MESSAGE
        else:
            show_results = True
            item_query = _build_supplier_query(
                request.GET,
                include_page=False,
                page_override=page_obj.number,
            )
            for supplier in page_suppliers:
                code = supplier.ma_nha_cung_cap
                row = build_supplier_display(supplier)
                row["detail_url"] = _supplier_detail_url(code, item_query)
                if can_manage:
                    row["edit_url"] = _supplier_action_url(
                        "inventory:supplier_update", code, item_query
                    )
                    if row["is_discontinued"]:
                        row["discontinue_url"] = None
                        row["reactivate_url"] = _supplier_action_url(
                            "inventory:supplier_reactivate", code, item_query
                        )
                    else:
                        row["discontinue_url"] = _supplier_action_url(
                            "inventory:supplier_discontinue", code, item_query
                        )
                        row["reactivate_url"] = None
                    row["delete_url"] = _supplier_action_url(
                        "inventory:supplier_delete", code, item_query
                    )
                rows.append(row)

    create_url = (
        _append_query(reverse("inventory:supplier_create"), item_query)
        if can_manage
        else None
    )

    context = {
        "form": form,
        "rows": rows,
        **pagination_context,
        "show_results": show_results,
        "is_filtered": is_filtered,
        "can_manage": can_manage,
        "create_url": create_url,
        "base_list_url": base_list_url,
        "address_preview_length": SUPPLIER_ADDRESS_PREVIEW_LENGTH,
        "empty_message": (
            NO_MATCH_SUPPLIER_MESSAGE if is_filtered else EMPTY_SUPPLIER_MESSAGE
        ),
        "load_error": load_error,
        "load_error_messages": _error_messages_list(load_error),
    }
    return render(request, "inventory/suppliers/list.html", context)


@login_required
def supplier_detail(request, code: str):
    user_roles = _require_supplier_view_access(request)
    if request.method not in _ALLOWED_READ_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_READ_METHODS))

    can_manage = can_manage_suppliers(user_roles)
    return_query = _build_supplier_query(request.GET, include_page=True)
    back_url = _supplier_list_url(return_query)

    try:
        supplier = get_supplier(code)
        if supplier is None:
            return _render_not_found(request, code, back_url)
        supplier_code = supplier.ma_nha_cung_cap
        latest_status_log = _build_latest_log_display(
            get_latest_status_log(supplier_code)
        )
    except DatabaseError:
        return render(
            request,
            "inventory/suppliers/detail.html",
            {
                "supplier": None,
                "latest_status_log": None,
                "can_manage": can_manage,
                "edit_url": None,
                "discontinue_url": None,
                "reactivate_url": None,
                "delete_url": None,
                "back_url": back_url,
                "load_error": SUPPLIER_LOAD_ERROR_MESSAGE,
                "load_error_messages": _error_messages_list(
                    SUPPLIER_LOAD_ERROR_MESSAGE
                ),
            },
        )

    supplier_display = build_supplier_display(supplier)
    context = {
        "supplier": supplier_display,
        "latest_status_log": latest_status_log,
        "can_manage": can_manage,
        "edit_url": (
            _supplier_action_url("inventory:supplier_update", supplier_code, return_query)
            if can_manage
            else None
        ),
        "discontinue_url": (
            _supplier_action_url(
                "inventory:supplier_discontinue", supplier_code, return_query
            )
            if can_manage and not supplier_display["is_discontinued"]
            else None
        ),
        "reactivate_url": (
            _supplier_action_url(
                "inventory:supplier_reactivate", supplier_code, return_query
            )
            if can_manage and supplier_display["is_discontinued"]
            else None
        ),
        "delete_url": (
            _supplier_action_url("inventory:supplier_delete", supplier_code, return_query)
            if can_manage
            else None
        ),
        "back_url": back_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return render(request, "inventory/suppliers/detail.html", context)


@login_required
def supplier_create(request):
    _require_supplier_manage_access(request)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_supplier_query(request.GET, include_page=True)
    cancel_url = _supplier_list_url(return_query)
    is_post = request.method == "POST"
    form = SupplierForm(data=request.POST if is_post else None)

    if is_post:
        try:
            is_valid = form.is_valid()
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
            is_valid = False

        if is_valid:
            try:
                created = create_supplier(
                    ten_nha_cung_cap=form.cleaned_data["ten_nha_cung_cap"],
                    so_dien_thoai=form.cleaned_data["so_dien_thoai"],
                    dia_chi=form.cleaned_data["dia_chi"],
                    email=form.cleaned_data["email"],
                    ma_so_thue=form.cleaned_data["ma_so_thue"],
                )
            except DuplicateTaxCodeError as exc:
                form.add_error("ma_so_thue", str(exc))
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
            else:
                messages.success(request, CREATE_SUCCESS_MESSAGE)
                return redirect(
                    _supplier_detail_url(created.ma_nha_cung_cap, return_query)
                )

    return render(
        request,
        "inventory/suppliers/form.html",
        {
            "form": form,
            "supplier": None,
            "is_edit": False,
            "cancel_url": cancel_url,
            "load_error": "",
            "load_error_messages": [],
        },
    )


@login_required
def supplier_update(request, code: str):
    _require_supplier_manage_access(request)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_supplier_query(request.GET, include_page=True)
    cancel_url = _supplier_list_url(return_query)
    is_post = request.method == "POST"

    def _render_form_error(supplier_obj=None):
        if is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = SUPPLIER_LOAD_ERROR_MESSAGE
        return render(
            request,
            "inventory/suppliers/form.html",
            {
                "form": None,
                "supplier": (
                    build_supplier_display(supplier_obj)
                    if supplier_obj is not None
                    else None
                ),
                "is_edit": True,
                "cancel_url": cancel_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    try:
        supplier = get_supplier(code)
    except DatabaseError:
        return _render_form_error()

    if supplier is None:
        return _render_not_found(request, code, cancel_url)

    supplier_code = supplier.ma_nha_cung_cap
    try:
        current_token = compute_supplier_identity_token(supplier_code)
        tax_code_locked = has_business_references(supplier)
    except DatabaseError:
        return _render_form_error(supplier)

    def _render_stale_update():
        messages.error(request, SUPPLIER_STALE_MESSAGE)
        try:
            refreshed = get_supplier(code)
            if refreshed is None:
                return _render_not_found(request, code, cancel_url)
            fresh_token = compute_supplier_identity_token(refreshed.ma_nha_cung_cap)
            fresh_locked = has_business_references(refreshed)
            fresh_form = SupplierForm(
                instance=refreshed,
                supplier_token=fresh_token,
                tax_code_locked=fresh_locked,
            )
        except DatabaseError:
            return render(
                request,
                "inventory/suppliers/form.html",
                {
                    "form": None,
                    "supplier": None,
                    "is_edit": True,
                    "cancel_url": cancel_url,
                    "load_error": "",
                    "load_error_messages": [],
                },
            )
        return render(
            request,
            "inventory/suppliers/form.html",
            {
                "form": fresh_form,
                "supplier": build_supplier_display(refreshed),
                "is_edit": True,
                "cancel_url": cancel_url,
                "load_error": "",
                "load_error_messages": [],
            },
        )

    expected_token = request.POST.get("supplier_token", "").strip() if is_post else ""
    if is_post and not tokens_match(current_token, expected_token):
        return _render_stale_update()

    form = SupplierForm(
        data=request.POST if is_post else None,
        instance=supplier,
        supplier_token=current_token,
        tax_code_locked=tax_code_locked,
    )

    if is_post:
        try:
            is_valid = form.is_valid()
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
            is_valid = False

        if is_valid:
            try:
                updated = update_supplier(
                    supplier_code,
                    ten_nha_cung_cap=form.cleaned_data["ten_nha_cung_cap"],
                    so_dien_thoai=form.cleaned_data["so_dien_thoai"],
                    dia_chi=form.cleaned_data["dia_chi"],
                    email=form.cleaned_data["email"],
                    ma_so_thue=form.cleaned_data["ma_so_thue"],
                    expected_token=expected_token,
                )
            except NhaCungCap.DoesNotExist:
                return _render_not_found(request, code, cancel_url)
            except SupplierStaleError:
                return _render_stale_update()
            except TaxCodeLockedError as exc:
                supplier.ma_so_thue = exc.current_tax_code
                form.lock_tax_code_field(
                    stored_tax_code=exc.current_tax_code,
                    reset_bound_value=True,
                )
                form.add_error("ma_so_thue", str(exc))
            except DuplicateTaxCodeError as exc:
                form.add_error("ma_so_thue", str(exc))
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
            else:
                messages.success(request, UPDATE_SUCCESS_MESSAGE)
                return redirect(
                    _supplier_detail_url(updated.ma_nha_cung_cap, return_query)
                )

    return render(
        request,
        "inventory/suppliers/form.html",
        {
            "form": form,
            "supplier": build_supplier_display(supplier),
            "is_edit": True,
            "cancel_url": cancel_url,
            "load_error": "",
            "load_error_messages": [],
        },
    )


def _handle_supplier_status_change(request, *, code: str, discontinue: bool):
    _require_supplier_manage_access(request)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_supplier_query(request.GET, include_page=True)
    cancel_url = _supplier_list_url(return_query)
    is_post = request.method == "POST"
    action_title = "Ngừng hợp tác" if discontinue else "Hợp tác lại"
    action_label_lower = "ngừng hợp tác" if discontinue else "hợp tác lại"
    already_message = (
        ALREADY_DISCONTINUED_MESSAGE if discontinue else ALREADY_ACTIVE_MESSAGE
    )
    success_message = (
        DISCONTINUE_SUCCESS_MESSAGE if discontinue else REACTIVATE_SUCCESS_MESSAGE
    )
    submit_variant = "danger" if discontinue else "primary"
    mutator = discontinue_supplier if discontinue else reactivate_supplier

    def _base_context(**overrides):
        ctx = {
            "supplier": None,
            "form": None,
            "is_discontinue": discontinue,
            "action_title": action_title,
            "action_label_lower": action_label_lower,
            "submit_variant": submit_variant,
            "cancel_url": cancel_url,
            "load_error": "",
            "load_error_messages": [],
        }
        ctx.update(overrides)
        return ctx

    def _render_stale_status():
        messages.error(request, SUPPLIER_STALE_MESSAGE)
        try:
            refreshed = get_supplier(code)
            if refreshed is None:
                return _render_not_found(request, code, cancel_url)
            refreshed_already = (
                is_supplier_discontinued(refreshed)
                if discontinue
                else not is_supplier_discontinued(refreshed)
            )
            fresh_form = None
            if not refreshed_already:
                fresh_token = compute_supplier_identity_token(
                    refreshed.ma_nha_cung_cap
                )
                fresh_form = SupplierStatusChangeForm(
                    action_label_lower=action_label_lower,
                    supplier_token=fresh_token,
                )
        except DatabaseError:
            return render(
                request,
                "inventory/suppliers/status_confirm.html",
                _base_context(),
            )
        return render(
            request,
            "inventory/suppliers/status_confirm.html",
            _base_context(
                supplier=build_supplier_display(refreshed),
                form=fresh_form,
            ),
        )

    expected_token = request.POST.get("supplier_token", "").strip() if is_post else ""
    try:
        supplier = get_supplier(code)
        if supplier is None:
            return _render_not_found(request, code, cancel_url)
        supplier_code = supplier.ma_nha_cung_cap
        detail_url = _supplier_detail_url(supplier_code, return_query)
        current_token = compute_supplier_identity_token(supplier_code)
    except DatabaseError:
        if is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = SUPPLIER_LOAD_ERROR_MESSAGE
        return render(
            request,
            "inventory/suppliers/status_confirm.html",
            _base_context(
                load_error=load_error,
                load_error_messages=_error_messages_list(load_error),
            ),
        )

    if is_post and not tokens_match(current_token, expected_token):
        return _render_stale_status()

    already_in_target_state = (
        is_supplier_discontinued(supplier)
        if discontinue
        else not is_supplier_discontinued(supplier)
    )
    if already_in_target_state:
        messages.warning(request, already_message)
        return redirect(detail_url)

    if is_post:
        form = SupplierStatusChangeForm(
            data=request.POST,
            action_label_lower=action_label_lower,
            supplier_token=current_token,
        )
        if form.is_valid():
            try:
                mutator(
                    supplier_code,
                    reason=form.cleaned_data["ly_do"],
                    user=request.user,
                    expected_token=expected_token,
                )
            except NhaCungCap.DoesNotExist:
                return _render_not_found(request, code, cancel_url)
            except SupplierStaleError:
                return _render_stale_status()
            except SupplierInvalidStatusTransitionError as exc:
                messages.warning(request, str(exc))
                return redirect(detail_url)
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
            else:
                messages.success(request, success_message)
                return redirect(detail_url)
    else:
        form = SupplierStatusChangeForm(
            action_label_lower=action_label_lower,
            supplier_token=current_token,
        )

    return render(
        request,
        "inventory/suppliers/status_confirm.html",
        _base_context(
            supplier=build_supplier_display(supplier),
            form=form,
        ),
    )


@login_required
def supplier_discontinue(request, code: str):
    return _handle_supplier_status_change(request, code=code, discontinue=True)


@login_required
def supplier_reactivate(request, code: str):
    return _handle_supplier_status_change(request, code=code, discontinue=False)


@login_required
def supplier_delete(request, code: str):
    _require_supplier_manage_access(request)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_supplier_query(request.GET, include_page=True)
    list_back_url = _supplier_list_url(return_query)
    is_post = request.method == "POST"

    def _error_response(*, record_save_error: bool = True):
        if is_post:
            if record_save_error:
                messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = SUPPLIER_LOAD_ERROR_MESSAGE
        return render(
            request,
            "inventory/suppliers/delete.html",
            {
                "supplier": None,
                "confirm_token": "",
                "is_blocked": False,
                "blocked_messages": [],
                "cancel_url": list_back_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    try:
        supplier = get_supplier(code)
    except DatabaseError:
        return _error_response()

    if supplier is None:
        return _render_not_found(request, code, list_back_url)

    supplier_code = supplier.ma_nha_cung_cap
    is_blocked = False
    blocked_message = ""
    save_error_recorded = False

    if is_post:
        expected_token = request.POST.get("confirm_token", "").strip()
        try:
            delete_supplier(
                supplier_code,
                user=request.user,
                expected_token=expected_token,
            )
        except NhaCungCap.DoesNotExist:
            return _render_not_found(request, code, list_back_url)
        except SupplierDeleteStaleError as exc:
            messages.error(request, str(exc))
            save_error_recorded = True
            try:
                refreshed = get_supplier(code)
                if refreshed is None:
                    return _render_not_found(request, code, list_back_url)
                supplier = refreshed
                is_blocked = bool(get_supplier_reference_blockers(supplier))
            except DatabaseError:
                return _error_response(record_save_error=False)
        except SupplierDeleteBlockedError as exc:
            is_blocked = True
            blocked_message = str(exc)
            messages.error(request, blocked_message)
            save_error_recorded = True
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
            save_error_recorded = True
            try:
                is_blocked = bool(get_supplier_reference_blockers(supplier))
            except DatabaseError:
                return _error_response(record_save_error=False)
        else:
            messages.success(request, DELETE_SUCCESS_MESSAGE)
            return redirect(list_back_url)
    else:
        try:
            is_blocked = bool(get_supplier_reference_blockers(supplier))
        except DatabaseError:
            return _error_response()
        if is_blocked:
            blocked_message = DELETE_BLOCKED_MESSAGE

    try:
        confirm_token = compute_supplier_delete_token(supplier)
    except DatabaseError:
        return _error_response(record_save_error=not save_error_recorded)

    return render(
        request,
        "inventory/suppliers/delete.html",
        {
            "supplier": build_supplier_display(supplier),
            "confirm_token": confirm_token,
            "is_blocked": is_blocked,
            "blocked_messages": (
                _error_messages_list(blocked_message)
                if is_blocked and not is_post
                else []
            ),
            "cancel_url": list_back_url,
            "load_error": "",
            "load_error_messages": [],
        },
    )
