"""Views for CN08 – Quản lý danh mục sách (Thể loại, Tác giả, Nhà xuất bản)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.http import Http404, HttpResponseNotAllowed, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse

from apps.books.catalog_forms import (
    CatalogFilterForm,
    CatalogItemForm,
    CatalogStatusChangeForm,
)
from apps.books.catalog_services import (
    AUDIT_ACTION_DISCONTINUE,
    CATALOG_DESCRIPTION_PREVIEW_LENGTH,
    CATALOG_LOAD_ERROR_MESSAGE,
    CATALOG_NOT_FOUND_MESSAGE,
    CATALOG_SPECS,
    DEFAULT_CATALOG_GROUP,
    EMPTY_CATALOG_MESSAGE,
    NO_MATCH_CATALOG_MESSAGE,
    SAVE_ERROR_MESSAGE,
    STATUS_AUDIT_ACTION_LABELS,
    CatalogDeleteBlockedError,
    CatalogDeleteStaleError,
    CatalogInvalidStatusTransitionError,
    CatalogSpec,
    CatalogStaleError,
    DuplicateCatalogNameError,
    build_catalog_display,
    can_manage_catalog,
    can_view_catalog,
    compute_catalog_delete_token,
    compute_catalog_identity_token,
    create_catalog_item,
    delete_catalog_item,
    discontinue_catalog_item,
    format_audit_actor,
    get_catalog_delete_blockers,
    get_catalog_item,
    get_catalog_spec,
    get_item_code,
    get_latest_status_log,
    get_linked_book_count,
    is_item_discontinued,
    query_catalog_items,
    reactivate_catalog_item,
    tokens_match,
    update_catalog_item,
)
from apps.books.models import TrangThaiSuDung
from apps.books.views import (
    _build_pagination_state,
    _empty_pagination_context,
    _error_messages_list,
)
from apps.common.context_processors import get_request_user_roles

_ALLOWED_READ_METHODS = ("GET", "HEAD")
_ALLOWED_WRITE_METHODS = ("GET", "HEAD", "POST")


def _require_catalog_view_access(request) -> set[str]:
    user_roles = get_request_user_roles(request)
    if not can_view_catalog(user_roles):
        raise PermissionDenied("Bạn không có quyền truy cập chức năng này.")
    return user_roles


def _resolve_catalog_spec_or_404(group: str) -> CatalogSpec:
    spec = get_catalog_spec(group)
    if spec is None:
        raise Http404("Không tìm thấy nhóm danh mục yêu cầu.")
    return spec


def _require_catalog_manage_access(request, group: str) -> tuple[set[str], CatalogSpec]:
    user_roles = _require_catalog_view_access(request)
    spec = _resolve_catalog_spec_or_404(group)
    if not can_manage_catalog(user_roles, spec):
        raise PermissionDenied(f"Bạn không có quyền chỉnh sửa {spec.label_lower}.")
    return user_roles, spec


def _build_catalog_query(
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
    if status in TrangThaiSuDung.values:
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


def _catalog_list_url(spec: CatalogSpec, query_string: str = "") -> str:
    base_url = reverse("books:catalog_list", kwargs={"group": spec.slug})
    return _append_query(base_url, query_string)


def _catalog_detail_url(spec: CatalogSpec, code: str, query_string: str = "") -> str:
    base_url = reverse(
        "books:catalog_detail", kwargs={"group": spec.slug, "code": code}
    )
    return _append_query(base_url, query_string)


def _catalog_action_url(
    url_name: str, spec: CatalogSpec, code: str, query_string: str = ""
) -> str:
    base_url = reverse(url_name, kwargs={"group": spec.slug, "code": code})
    return _append_query(base_url, query_string)


def _build_tabs(active_spec: CatalogSpec) -> list[dict]:
    return [
        {
            "slug": entry.slug,
            "label": entry.label,
            "url": reverse("books:catalog_list", kwargs={"group": entry.slug}),
            "is_active": entry.slug == active_spec.slug,
        }
        for entry in CATALOG_SPECS
    ]


def _render_not_found(request, spec: CatalogSpec, code: str, back_url: str):
    return render(
        request,
        "books/catalog/not_found.html",
        {
            "spec": spec,
            "code": code,
            "back_url": back_url,
            "not_found_message": CATALOG_NOT_FOUND_MESSAGE,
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
def catalog_index(request):
    _require_catalog_view_access(request)
    if request.method not in _ALLOWED_READ_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_READ_METHODS))
    return redirect("books:catalog_list", group=DEFAULT_CATALOG_GROUP)


@login_required
def catalog_list(request, group: str):
    user_roles = _require_catalog_view_access(request)
    spec = _resolve_catalog_spec_or_404(group)
    if request.method not in _ALLOWED_READ_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_READ_METHODS))

    can_manage = can_manage_catalog(user_roles, spec)
    base_list_url = _catalog_list_url(spec)
    is_submitted = "q" in request.GET or "trang_thai" in request.GET
    if is_submitted:
        form = CatalogFilterForm(data=request.GET, spec=spec)
    else:
        form = CatalogFilterForm(spec=spec)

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
        filter_query = _build_catalog_query(request.GET, include_page=False)
        try:
            items = query_catalog_items(spec, keyword=keyword, status=status)
            page_obj, page_items_list, pagination_context = _build_pagination_state(
                items,
                request.GET.get("page"),
                base_url=base_list_url,
                return_query=filter_query,
            )
        except DatabaseError:
            load_error = CATALOG_LOAD_ERROR_MESSAGE
        else:
            show_results = True
            item_query = _build_catalog_query(
                request.GET,
                include_page=False,
                page_override=page_obj.number,
            )
            for item in page_items_list:
                code = get_item_code(spec, item)
                row = build_catalog_display(spec, item)
                row["detail_url"] = _catalog_detail_url(spec, code, item_query)
                if can_manage:
                    row["edit_url"] = _catalog_action_url(
                        "books:catalog_update", spec, code, item_query
                    )
                    if row["is_discontinued"]:
                        row["discontinue_url"] = None
                        row["reactivate_url"] = _catalog_action_url(
                            "books:catalog_reactivate", spec, code, item_query
                        )
                    else:
                        row["discontinue_url"] = _catalog_action_url(
                            "books:catalog_discontinue", spec, code, item_query
                        )
                        row["reactivate_url"] = None
                    row["delete_url"] = _catalog_action_url(
                        "books:catalog_delete", spec, code, item_query
                    )
                rows.append(row)

    create_url = (
        _append_query(
            reverse("books:catalog_create", kwargs={"group": spec.slug}),
            item_query,
        )
        if can_manage
        else None
    )

    context = {
        "spec": spec,
        "tabs": _build_tabs(spec),
        "form": form,
        "rows": rows,
        **pagination_context,
        "show_results": show_results,
        "is_filtered": is_filtered,
        "has_active_filters": is_filtered or bool(form.errors),
        "can_manage": can_manage,
        "create_url": create_url,
        "base_list_url": base_list_url,
        "description_preview_length": CATALOG_DESCRIPTION_PREVIEW_LENGTH,
        "empty_message": (
            NO_MATCH_CATALOG_MESSAGE if is_filtered else EMPTY_CATALOG_MESSAGE
        ),
        "load_error": load_error,
        "load_error_messages": _error_messages_list(load_error),
    }
    return render(request, "books/catalog/list.html", context)


@login_required
def catalog_detail(request, group: str, code: str):
    user_roles = _require_catalog_view_access(request)
    spec = _resolve_catalog_spec_or_404(group)
    if request.method not in _ALLOWED_READ_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_READ_METHODS))

    can_manage = can_manage_catalog(user_roles, spec)
    return_query = _build_catalog_query(request.GET, include_page=True)
    back_url = _catalog_list_url(spec, return_query)

    try:
        item = get_catalog_item(spec, code)
        if item is None:
            return _render_not_found(request, spec, code, back_url)
        item_code = get_item_code(spec, item)
        linked_book_count = get_linked_book_count(spec, item)
        latest_status_log = _build_latest_log_display(
            get_latest_status_log(spec, item_code)
        )
    except DatabaseError:
        return render(
            request,
            "books/catalog/detail.html",
            {
                "spec": spec,
                "item": None,
                "linked_book_count": 0,
                "latest_status_log": None,
                "can_manage": can_manage,
                "edit_url": None,
                "discontinue_url": None,
                "reactivate_url": None,
                "delete_url": None,
                "back_url": back_url,
                "load_error": CATALOG_LOAD_ERROR_MESSAGE,
                "load_error_messages": _error_messages_list(CATALOG_LOAD_ERROR_MESSAGE),
            },
        )

    item_display = build_catalog_display(spec, item)
    context = {
        "spec": spec,
        "item": item_display,
        "linked_book_count": linked_book_count,
        "latest_status_log": latest_status_log,
        "can_manage": can_manage,
        "edit_url": (
            _catalog_action_url("books:catalog_update", spec, item_code, return_query)
            if can_manage
            else None
        ),
        "discontinue_url": (
            _catalog_action_url(
                "books:catalog_discontinue", spec, item_code, return_query
            )
            if can_manage and not item_display["is_discontinued"]
            else None
        ),
        "reactivate_url": (
            _catalog_action_url(
                "books:catalog_reactivate", spec, item_code, return_query
            )
            if can_manage and item_display["is_discontinued"]
            else None
        ),
        "delete_url": (
            _catalog_action_url("books:catalog_delete", spec, item_code, return_query)
            if can_manage
            else None
        ),
        "back_url": back_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return render(request, "books/catalog/detail.html", context)


@login_required
def catalog_create(request, group: str):
    _user_roles, spec = _require_catalog_manage_access(request, group)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_catalog_query(request.GET, include_page=True)
    cancel_url = _catalog_list_url(spec, return_query)
    is_post = request.method == "POST"
    form = CatalogItemForm(data=request.POST if is_post else None, spec=spec)

    if is_post:
        try:
            is_valid = form.is_valid()
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
            is_valid = False

        if is_valid:
            try:
                created = create_catalog_item(
                    spec,
                    ten=form.cleaned_data["ten"],
                    mo_ta=form.cleaned_data["mo_ta"],
                )
            except DuplicateCatalogNameError as exc:
                form.add_error("ten", str(exc))
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
            else:
                messages.success(request, spec.create_success_message)
                return redirect(
                    _catalog_detail_url(spec, get_item_code(spec, created), return_query)
                )

    return render(
        request,
        "books/catalog/form.html",
        {
            "spec": spec,
            "form": form,
            "item": None,
            "is_edit": False,
            "cancel_url": cancel_url,
            "load_error": "",
            "load_error_messages": [],
        },
    )


@login_required
def catalog_update(request, group: str, code: str):
    _user_roles, spec = _require_catalog_manage_access(request, group)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_catalog_query(request.GET, include_page=True)
    cancel_url = _catalog_list_url(spec, return_query)
    is_post = request.method == "POST"

    try:
        item = get_catalog_item(spec, code)
    except DatabaseError:
        if is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = CATALOG_LOAD_ERROR_MESSAGE
        return render(
            request,
            "books/catalog/form.html",
            {
                "spec": spec,
                "form": None,
                "item": None,
                "is_edit": True,
                "cancel_url": cancel_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    if item is None:
        return _render_not_found(request, spec, code, cancel_url)

    item_code = get_item_code(spec, item)
    try:
        current_token = compute_catalog_identity_token(spec, item_code)
    except DatabaseError:
        if is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = CATALOG_LOAD_ERROR_MESSAGE
        return render(
            request,
            "books/catalog/form.html",
            {
                "spec": spec,
                "form": None,
                "item": build_catalog_display(spec, item),
                "is_edit": True,
                "cancel_url": cancel_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    def _render_stale_update():
        messages.error(request, spec.stale_message)
        try:
            refreshed = get_catalog_item(spec, code)
            if refreshed is None:
                return _render_not_found(request, spec, code, cancel_url)
            fresh_token = compute_catalog_identity_token(
                spec, get_item_code(spec, refreshed)
            )
            fresh_form = CatalogItemForm(
                spec=spec,
                instance=refreshed,
                catalog_token=fresh_token,
            )
        except DatabaseError:
            return render(
                request,
                "books/catalog/form.html",
                {
                    "spec": spec,
                    "form": None,
                    "item": None,
                    "is_edit": True,
                    "cancel_url": cancel_url,
                    "load_error": "",
                    "load_error_messages": [],
                },
            )
        return render(
            request,
            "books/catalog/form.html",
            {
                "spec": spec,
                "form": fresh_form,
                "item": build_catalog_display(spec, refreshed),
                "is_edit": True,
                "cancel_url": cancel_url,
                "load_error": "",
                "load_error_messages": [],
            },
        )

    expected_token = request.POST.get("catalog_token", "").strip() if is_post else ""
    if is_post and not tokens_match(current_token, expected_token):
        return _render_stale_update()

    form = CatalogItemForm(
        data=request.POST if is_post else None,
        spec=spec,
        instance=item,
        catalog_token=current_token,
    )

    if is_post:
        try:
            is_valid = form.is_valid()
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
            is_valid = False

        if is_valid:
            try:
                updated = update_catalog_item(
                    spec,
                    item_code,
                    ten=form.cleaned_data["ten"],
                    mo_ta=form.cleaned_data["mo_ta"],
                    expected_token=expected_token,
                )
            except spec.model.DoesNotExist:
                return _render_not_found(request, spec, code, cancel_url)
            except CatalogStaleError:
                return _render_stale_update()
            except DuplicateCatalogNameError as exc:
                form.add_error("ten", str(exc))
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
            else:
                messages.success(request, spec.update_success_message)
                return redirect(
                    _catalog_detail_url(spec, get_item_code(spec, updated), return_query)
                )

    return render(
        request,
        "books/catalog/form.html",
        {
            "spec": spec,
            "form": form,
            "item": build_catalog_display(spec, item),
            "is_edit": True,
            "cancel_url": cancel_url,
            "load_error": "",
            "load_error_messages": [],
        },
    )


def _handle_catalog_status_change(
    request,
    *,
    group: str,
    code: str,
    discontinue: bool,
):
    _user_roles, spec = _require_catalog_manage_access(request, group)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_catalog_query(request.GET, include_page=True)
    cancel_url = _catalog_list_url(spec, return_query)
    is_post = request.method == "POST"
    action_title = "Ngừng sử dụng" if discontinue else "Sử dụng lại"
    action_label_lower = "ngừng sử dụng" if discontinue else "sử dụng lại"
    already_message = (
        spec.already_discontinued_message if discontinue else spec.already_active_message
    )
    success_message = (
        spec.discontinue_success_message if discontinue else spec.reactivate_success_message
    )
    submit_variant = "danger" if discontinue else "primary"
    mutator = discontinue_catalog_item if discontinue else reactivate_catalog_item

    def _base_context(**overrides):
        ctx = {
            "spec": spec,
            "item": None,
            "linked_book_count": 0,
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
        messages.error(request, spec.stale_message)
        try:
            refreshed = get_catalog_item(spec, code)
            if refreshed is None:
                return _render_not_found(request, spec, code, cancel_url)
            refreshed_code = get_item_code(spec, refreshed)
            refreshed_count = get_linked_book_count(spec, refreshed)
            refreshed_already = (
                is_item_discontinued(refreshed)
                if discontinue
                else not is_item_discontinued(refreshed)
            )
            fresh_form = None
            if not refreshed_already:
                fresh_token = compute_catalog_identity_token(spec, refreshed_code)
                fresh_form = CatalogStatusChangeForm(
                    action_label_lower=action_label_lower,
                    spec=spec,
                    catalog_token=fresh_token,
                )
        except DatabaseError:
            return render(
                request,
                "books/catalog/status_confirm.html",
                _base_context(),
            )
        return render(
            request,
            "books/catalog/status_confirm.html",
            _base_context(
                item=build_catalog_display(spec, refreshed),
                linked_book_count=refreshed_count,
                form=fresh_form,
            ),
        )

    expected_token = request.POST.get("catalog_token", "").strip() if is_post else ""
    try:
        item = get_catalog_item(spec, code)
        if item is None:
            return _render_not_found(request, spec, code, cancel_url)
        item_code = get_item_code(spec, item)
        detail_url = _catalog_detail_url(spec, item_code, return_query)
        current_token = compute_catalog_identity_token(spec, item_code)
    except DatabaseError:
        if is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = CATALOG_LOAD_ERROR_MESSAGE
        return render(
            request,
            "books/catalog/status_confirm.html",
            _base_context(
                load_error=load_error,
                load_error_messages=_error_messages_list(load_error),
            ),
        )

    if is_post and not tokens_match(current_token, expected_token):
        return _render_stale_status()

    already_in_target_state = (
        is_item_discontinued(item) if discontinue else not is_item_discontinued(item)
    )
    if already_in_target_state:
        messages.warning(request, already_message)
        return redirect(detail_url)

    try:
        linked_book_count = get_linked_book_count(spec, item)
    except DatabaseError:
        if is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = CATALOG_LOAD_ERROR_MESSAGE
        return render(
            request,
            "books/catalog/status_confirm.html",
            _base_context(
                load_error=load_error,
                load_error_messages=_error_messages_list(load_error),
            ),
        )

    if is_post:
        form = CatalogStatusChangeForm(
            data=request.POST,
            action_label_lower=action_label_lower,
            spec=spec,
            catalog_token=current_token,
        )
        if form.is_valid():
            try:
                mutator(
                    spec,
                    item_code,
                    reason=form.cleaned_data["ly_do"],
                    user=request.user,
                    expected_token=expected_token,
                )
            except spec.model.DoesNotExist:
                return _render_not_found(request, spec, code, cancel_url)
            except CatalogStaleError:
                return _render_stale_status()
            except CatalogInvalidStatusTransitionError as exc:
                messages.warning(request, str(exc))
                return redirect(detail_url)
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
            else:
                messages.success(request, success_message)
                return redirect(detail_url)
    else:
        form = CatalogStatusChangeForm(
            action_label_lower=action_label_lower,
            spec=spec,
            catalog_token=current_token,
        )

    return render(
        request,
        "books/catalog/status_confirm.html",
        _base_context(
            item=build_catalog_display(spec, item),
            linked_book_count=linked_book_count,
            form=form,
        ),
    )


@login_required
def catalog_discontinue(request, group: str, code: str):
    return _handle_catalog_status_change(
        request, group=group, code=code, discontinue=True
    )


@login_required
def catalog_reactivate(request, group: str, code: str):
    return _handle_catalog_status_change(
        request, group=group, code=code, discontinue=False
    )


@login_required
def catalog_delete(request, group: str, code: str):
    _user_roles, spec = _require_catalog_manage_access(request, group)
    if request.method not in _ALLOWED_WRITE_METHODS:
        return HttpResponseNotAllowed(list(_ALLOWED_WRITE_METHODS))

    return_query = _build_catalog_query(request.GET, include_page=True)
    list_back_url = _catalog_list_url(spec, return_query)
    is_post = request.method == "POST"

    def _error_response(*, record_save_error: bool = True):
        if is_post:
            if record_save_error:
                messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = CATALOG_LOAD_ERROR_MESSAGE
        return render(
            request,
            "books/catalog/delete.html",
            {
                "spec": spec,
                "item": None,
                "confirm_token": "",
                "linked_book_count": 0,
                "is_blocked": False,
                "blocked_messages": [],
                "cancel_url": list_back_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    try:
        item = get_catalog_item(spec, code)
    except DatabaseError:
        return _error_response()

    if item is None:
        return _render_not_found(request, spec, code, list_back_url)

    item_code = get_item_code(spec, item)
    is_blocked = False
    blocked_message = ""
    linked_book_count = 0
    save_error_recorded = False

    if is_post:
        expected_token = request.POST.get("confirm_token", "").strip()
        try:
            delete_catalog_item(
                spec,
                item_code,
                user=request.user,
                expected_token=expected_token,
            )
        except spec.model.DoesNotExist:
            return _render_not_found(request, spec, code, list_back_url)
        except CatalogDeleteStaleError as exc:
            messages.error(request, str(exc))
            save_error_recorded = True
            try:
                refreshed = get_catalog_item(spec, code)
                if refreshed is None:
                    return _render_not_found(request, spec, code, list_back_url)
                item = refreshed
                blockers = get_catalog_delete_blockers(spec, item)
                is_blocked = blockers.is_blocked
                linked_book_count = blockers.book_count
            except DatabaseError:
                return _error_response(record_save_error=False)
        except CatalogDeleteBlockedError as exc:
            is_blocked = True
            blocked_message = str(exc)
            linked_book_count = exc.blockers.book_count
            messages.error(request, blocked_message)
            save_error_recorded = True
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
            save_error_recorded = True
            try:
                blockers = get_catalog_delete_blockers(spec, item)
                is_blocked = blockers.is_blocked
                linked_book_count = blockers.book_count
            except DatabaseError:
                return _error_response(record_save_error=False)
        else:
            messages.success(request, spec.delete_success_message)
            return redirect(list_back_url)
    else:
        try:
            blockers = get_catalog_delete_blockers(spec, item)
        except DatabaseError:
            return _error_response()
        is_blocked = blockers.is_blocked
        linked_book_count = blockers.book_count
        if is_blocked:
            blocked_message = blockers.format_message(spec)

    try:
        confirm_token = compute_catalog_delete_token(spec, item)
    except DatabaseError:
        return _error_response(record_save_error=not save_error_recorded)

    return render(
        request,
        "books/catalog/delete.html",
        {
            "spec": spec,
            "item": build_catalog_display(spec, item),
            "confirm_token": confirm_token,
            "linked_book_count": linked_book_count,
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
