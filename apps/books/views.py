"""Views for CN06 – Tra cứu sách and CN07 – Quản lý thông tin sách."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db import DatabaseError
from django.http import HttpResponseNotAllowed, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.books.forms import BookDiscontinueForm, BookForm, BookSearchForm
from apps.books.models import NhaXuatBan, Sach, TacGia, TheLoai
from apps.books.search import (
    COMBINE_AND,
    EMPTY_SCOPE_MESSAGE,
    LOAD_ERROR_MESSAGE,
    NO_RESULTS_MESSAGE,
    SORT_DEFAULT,
    SORT_PARAM_NAME,
    STATUS_PARAM_NAME,
    BookSearchCriteria,
    build_book_display,
    can_access_books,
    can_view_discontinued,
    get_book_stock_quantity,
    get_books_base_queryset,
    get_category_choices,
    get_sort_label,
    get_unfiltered_books_queryset,
    is_discontinued,
    query_books,
)
from apps.books.services import (
    ALREADY_DISCONTINUED_MESSAGE,
    BOOK_STALE_MESSAGE,
    CREATE_SUCCESS_MESSAGE,
    DELETE_BLOCKED_MESSAGE,
    DELETE_STALE_MESSAGE,
    DELETE_SUCCESS_MESSAGE,
    DISCONTINUE_SUCCESS_MESSAGE,
    SAVE_ERROR_MESSAGE,
    UNSET,
    UPDATE_SUCCESS_MESSAGE,
    BookAlreadyDiscontinuedError,
    BookDeleteBlockedError,
    BookDeleteStaleError,
    BookDiscontinuedEditError,
    BookStaleError,
    DuplicateISBNError,
    InactiveCatalogError,
    can_delete_books,
    can_manage_books,
    compute_book_delete_token,
    compute_book_identity_token,
    create_book,
    delete_book,
    discontinue_book,
    format_delete_blocked_message,
    get_delete_blockers,
    tokens_match,
    update_book,
)
from apps.common.context_processors import get_request_user_roles

SEARCH_PARAM_NAMES: tuple[str, ...] = tuple(BookSearchForm.base_fields.keys())
MULTI_VALUE_SEARCH_PARAMS: frozenset[str] = frozenset({"the_loai", STATUS_PARAM_NAME})
ADVANCED_FILTER_FIELDS: tuple[str, ...] = ("the_loai", "gia_tu", "gia_den", "ket_hop")
BOOK_LIST_PAGE_SIZE = 20
MANAGE_LIST_PAGE_SIZE = BOOK_LIST_PAGE_SIZE


def _has_non_empty_field_value(form, field_name: str) -> bool:
    if field_name not in form.fields:
        return False
    value = form[field_name].value()
    if value is None:
        return False
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(str(item).strip() != "" for item in value)
    return str(value).strip() != ""


def _build_book_filter_ui_state(form, *, allow_sort: bool) -> dict:
    """Compute display-only filter disclosure state for book list pages."""
    active_advanced = 0
    if _has_non_empty_field_value(form, "the_loai"):
        active_advanced += 1
    if _has_non_empty_field_value(form, "gia_tu"):
        active_advanced += 1
    if _has_non_empty_field_value(form, "gia_den"):
        active_advanced += 1
    ket_hop_val = (
        str(form["ket_hop"].value() or "").strip() if "ket_hop" in form.fields else ""
    )
    if ket_hop_val and ket_hop_val != COMBINE_AND:
        active_advanced += 1

    has_advanced_errors = any(name in form.errors for name in ADVANCED_FILTER_FIELDS)
    advanced_filters_open = active_advanced > 0 or has_advanced_errors

    has_primary_filter = _has_non_empty_field_value(
        form, "q"
    ) or _has_non_empty_field_value(form, STATUS_PARAM_NAME)
    has_custom_sort = False
    if allow_sort and SORT_PARAM_NAME in form.fields:
        sort_val = str(form[SORT_PARAM_NAME].value() or "").strip()
        has_custom_sort = bool(sort_val and sort_val != SORT_DEFAULT)

    has_active_filters = (
        has_primary_filter
        or active_advanced > 0
        or has_custom_sort
        or bool(form.errors)
    )
    return {
        "active_advanced_filter_count": active_advanced,
        "advanced_filters_open": advanced_filters_open,
        "has_active_filters": has_active_filters,
    }


def _get_search_param_names(*, allow_sort: bool, allow_status: bool) -> tuple[str, ...]:
    return tuple(
        key
        for key in SEARCH_PARAM_NAMES
        if (allow_sort or key != SORT_PARAM_NAME)
        and (allow_status or key != STATUS_PARAM_NAME)
    )


def _require_book_access(request) -> set[str]:
    user_roles = get_request_user_roles(request)
    if not can_access_books(user_roles):
        raise PermissionDenied("Bạn không có quyền truy cập chức năng này.")
    return user_roles


def _require_book_manage_access(request) -> set[str]:
    user_roles = get_request_user_roles(request)
    if not can_manage_books(user_roles):
        raise PermissionDenied("Bạn không có quyền truy cập chức năng này.")
    return user_roles


def _require_book_delete_access(request) -> set[str]:
    user_roles = get_request_user_roles(request)
    if not can_delete_books(user_roles):
        raise PermissionDenied("Bạn không có quyền xóa sách.")
    return user_roles


def _build_return_query(
    params, *, param_names: tuple[str, ...] = SEARCH_PARAM_NAMES
) -> str:
    preserved = QueryDict(mutable=True)
    for key in param_names:
        if key in MULTI_VALUE_SEARCH_PARAMS and hasattr(params, "getlist"):
            values = [v for v in params.getlist(key) if v is not None and v != ""]
            if values:
                preserved.setlist(key, values)
            continue
        value = params.get(key)
        if value is not None and value != "":
            preserved[key] = value
    return preserved.urlencode()


def _build_back_url(
    params, *, can_manage: bool = False, allow_status: bool = False
) -> str:
    if can_manage and params.get("source") == "manage":
        base_url = reverse("books:manage_list")
        param_names = _get_search_param_names(
            allow_sort=False, allow_status=allow_status
        )
    else:
        base_url = reverse("books:search")
        param_names = _get_search_param_names(
            allow_sort=True, allow_status=allow_status
        )
    preserved = QueryDict(
        _build_return_query(params, param_names=param_names),
        mutable=True,
    )
    page = params.get("page")
    if page:
        preserved["page"] = page
    query_string = preserved.urlencode()
    return f"{base_url}?{query_string}" if query_string else base_url


def _manage_detail_url(ma_sach: str) -> str:
    """Detail URL opened from the management flow, where management actions are shown."""
    return f"{reverse('books:detail', kwargs={'ma_sach': ma_sach})}?source=manage"


def _build_page_url(base_url: str, return_query: str, page_number: int) -> str:
    params = QueryDict(return_query, mutable=True)
    params["page"] = str(page_number)
    return f"{base_url}?{params.urlencode()}"


def _paginate_books(items, raw_page, page_size: int):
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


def _empty_pagination_context() -> dict:
    return {
        "page_obj": None,
        "prev_page_url": None,
        "next_page_url": None,
        "page_items": [],
        "result_count": 0,
    }


def _build_pagination_state(
    books, raw_page, *, base_url: str, return_query: str
) -> tuple[object, list, dict]:
    page_obj = _paginate_books(books, raw_page, BOOK_LIST_PAGE_SIZE)
    page_books = list(page_obj.object_list)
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
    return page_obj, page_books, pagination_context


def _load_book_form_catalog() -> dict[str, list]:
    return {
        "nha_xuat_ban": list(
            NhaXuatBan.objects.order_by("ten_nha_xuat_ban", "ma_nha_xuat_ban")
        ),
        "tac_gia": list(TacGia.objects.order_by("ten_tac_gia", "ma_tac_gia")),
        "the_loai": list(TheLoai.objects.order_by("ten_the_loai", "ma_the_loai")),
    }


def _render_book_form_error(
    request,
    *,
    book_display: dict | None,
    is_edit: bool,
    cancel_url: str,
    is_post: bool,
    save_error_recorded: bool = False,
):
    if is_post:
        if not save_error_recorded:
            messages.error(request, SAVE_ERROR_MESSAGE)
        load_error = ""
    else:
        load_error = LOAD_ERROR_MESSAGE
    return render(
        request,
        "books/book_form.html",
        {
            "form": None,
            "book": book_display,
            "is_edit": is_edit,
            "cancel_url": cancel_url,
            "load_error": load_error,
            "load_error_messages": _error_messages_list(load_error),
        },
    )


def _render_book_form_safe(
    request,
    context: dict,
    *,
    is_post: bool,
    save_error_recorded: bool = False,
):
    try:
        return render(request, "books/book_form.html", context)
    except DatabaseError:
        return _render_book_form_error(
            request,
            book_display=context.get("book"),
            is_edit=context["is_edit"],
            cancel_url=context["cancel_url"],
            is_post=is_post,
            save_error_recorded=save_error_recorded,
        )


def _render_book_not_found(
    request, ma_sach: str, back_url: str, *, from_manage: bool = False
):
    return render(
        request,
        "books/book_not_found.html",
        {
            "ma_sach": ma_sach,
            "back_url": back_url,
            "section_title": "Quản lý sách" if from_manage else "Tra cứu sách",
            "back_list_label": (
                "danh sách quản lý sách" if from_manage else "danh sách tra cứu"
            ),
        },
        status=404,
    )


def _error_messages_list(message: str) -> list[dict[str, str]]:
    return [{"level_tag": "error", "message": message}] if message else []


def _execute_book_search(
    request,
    user_roles: set[str],
    *,
    allow_sort: bool = False,
):
    allow_status = can_view_discontinued(user_roles)
    param_names = _get_search_param_names(
        allow_sort=allow_sort, allow_status=allow_status
    )
    is_submitted = any(key in request.GET for key in param_names)
    books = []
    show_results = False
    is_search = False
    active_sort = SORT_DEFAULT
    load_error = ""
    return_query = ""

    try:
        category_choices = get_category_choices()
    except DatabaseError:
        initial = {
            key: (
                [v for v in request.GET.getlist(key) if v != ""]
                if key in MULTI_VALUE_SEARCH_PARAMS
                else request.GET.get(key, "")
            )
            for key in param_names
        }
        if not initial["ket_hop"]:
            initial["ket_hop"] = COMBINE_AND
        form = BookSearchForm(
            category_choices=[],
            initial=initial,
            include_sort=allow_sort,
            include_status=allow_status,
        )
        load_error = LOAD_ERROR_MESSAGE
        return (
            form,
            books,
            show_results,
            is_search,
            load_error,
            return_query,
            active_sort,
        )

    if is_submitted:
        form = BookSearchForm(
            data=request.GET,
            category_choices=category_choices,
            include_sort=allow_sort,
            include_status=allow_status,
        )
        if form.is_valid():
            criteria = form.to_criteria()
            if criteria.has_conditions or (allow_sort and criteria.has_custom_sort):
                return_query = _build_return_query(form.data, param_names=param_names)
        else:
            criteria = None
    else:
        initial = {"ket_hop": COMBINE_AND}
        if allow_sort:
            initial[SORT_PARAM_NAME] = SORT_DEFAULT
        form = BookSearchForm(
            category_choices=category_choices,
            initial=initial,
            include_sort=allow_sort,
            include_status=allow_status,
        )
        criteria = BookSearchCriteria()

    if criteria is not None:
        is_search = criteria.has_conditions
        active_sort = criteria.sap_xep if allow_sort else SORT_DEFAULT
        try:
            deferred_queryset = (
                None
                if criteria.has_conditions
                else get_unfiltered_books_queryset(user_roles, active_sort)
            )
            books = (
                deferred_queryset
                if deferred_queryset is not None
                else query_books(user_roles, criteria)
            )
        except DatabaseError:
            load_error = LOAD_ERROR_MESSAGE
        else:
            show_results = True

    return form, books, show_results, is_search, load_error, return_query, active_sort


@login_required
@require_http_methods(["GET"])
def book_search(request):
    user_roles = _require_book_access(request)
    search_url = reverse("books:search")
    form, books, show_results, is_search, load_error, return_query, active_sort = (
        _execute_book_search(request, user_roles, allow_sort=True)
    )

    book_rows: list[dict] = []
    pagination_context = _empty_pagination_context()

    if show_results:
        try:
            page_obj, page_books, pagination_context = _build_pagination_state(
                books,
                request.GET.get("page"),
                base_url=search_url,
                return_query=return_query,
            )
        except DatabaseError:
            load_error = LOAD_ERROR_MESSAGE
            show_results = False
        else:
            detail_params = QueryDict(return_query, mutable=True)
            if page_obj.number > 1:
                detail_params["page"] = str(page_obj.number)
            detail_query = detail_params.urlencode()

            for book in page_books:
                detail_url = reverse("books:detail", kwargs={"ma_sach": book.ma_sach})
                if detail_query:
                    detail_url = f"{detail_url}?{detail_query}"
                book_rows.append(build_book_display(book, detail_url=detail_url))

    context = {
        "form": form,
        "book_rows": book_rows,
        **pagination_context,
        **_build_book_filter_ui_state(form, allow_sort=True),
        "show_results": show_results,
        "is_search": is_search,
        "has_custom_sort": active_sort != SORT_DEFAULT,
        "sort_label": get_sort_label(active_sort),
        "empty_message": NO_RESULTS_MESSAGE if is_search else EMPTY_SCOPE_MESSAGE,
        "load_error": load_error,
        "load_error_messages": _error_messages_list(load_error),
    }
    return render(request, "books/book_search.html", context)


@login_required
def book_manage_list(request):
    user_roles = _require_book_manage_access(request)
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])

    manage_list_url = reverse("books:manage_list")
    form, books, show_results, is_search, load_error, return_query, _active_sort = (
        _execute_book_search(request, user_roles, allow_sort=False)
    )

    book_rows: list[dict] = []
    pagination_context = _empty_pagination_context()

    if show_results:
        try:
            page_obj, page_books, pagination_context = _build_pagination_state(
                books,
                request.GET.get("page"),
                base_url=manage_list_url,
                return_query=return_query,
            )
        except DatabaseError:
            load_error = LOAD_ERROR_MESSAGE
            show_results = False
        else:
            detail_params = QueryDict(return_query, mutable=True)
            detail_params["source"] = "manage"
            if page_obj.number > 1:
                detail_params["page"] = str(page_obj.number)
            detail_query = detail_params.urlencode()

            for book in page_books:
                detail_url = (
                    f"{reverse('books:detail', kwargs={'ma_sach': book.ma_sach})}"
                    f"?{detail_query}"
                )
                book_rows.append(build_book_display(book, detail_url=detail_url))

    context = {
        "form": form,
        "book_rows": book_rows,
        **pagination_context,
        **_build_book_filter_ui_state(form, allow_sort=False),
        "show_results": show_results,
        "is_search": is_search,
        "empty_message": NO_RESULTS_MESSAGE if is_search else EMPTY_SCOPE_MESSAGE,
        "load_error": load_error,
        "load_error_messages": _error_messages_list(load_error),
    }
    return render(request, "books/book_manage_list.html", context)


@login_required
def book_create(request):
    _require_book_manage_access(request)
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    cancel_url = reverse("books:manage_list")
    is_post = request.method == "POST"
    save_error_recorded = False

    try:
        catalog = _load_book_form_catalog()
        form = BookForm(data=request.POST if is_post else None, catalog=catalog)
    except DatabaseError:
        return _render_book_form_error(
            request,
            book_display=None,
            is_edit=False,
            cancel_url=cancel_url,
            is_post=is_post,
        )

    if is_post:
        try:
            is_valid = form.is_valid()
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
            save_error_recorded = True
            is_valid = False

        if is_valid:
            try:
                book = create_book(
                    ten_sach=form.cleaned_data["ten_sach"],
                    isbn=form.cleaned_data["isbn"],
                    nam_xuat_ban=form.cleaned_data["nam_xuat_ban"],
                    gia_ban_hien_hanh=form.cleaned_data["gia_ban_hien_hanh"],
                    mo_ta=form.cleaned_data["mo_ta"],
                    nha_xuat_ban=form.cleaned_data["nha_xuat_ban"],
                    authors=form.cleaned_data["tac_gia"],
                    categories=form.cleaned_data["the_loai"],
                )
            except DuplicateISBNError as exc:
                form.add_error("isbn", str(exc))
            except InactiveCatalogError as exc:
                form.add_error(exc.field_name, str(exc))
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
                save_error_recorded = True
            else:
                messages.success(request, CREATE_SUCCESS_MESSAGE)
                return redirect(_manage_detail_url(book.ma_sach))

    context = {
        "form": form,
        "book": None,
        "is_edit": False,
        "cancel_url": cancel_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return _render_book_form_safe(
        request, context, is_post=is_post, save_error_recorded=save_error_recorded
    )


@login_required
def book_update(request, ma_sach: str):
    _require_book_manage_access(request)
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    manage_list_url = reverse("books:manage_list")
    is_post = request.method == "POST"
    save_error_recorded = False

    try:
        book = get_books_base_queryset().filter(pk=ma_sach).first()
    except DatabaseError:
        return _render_book_form_error(
            request,
            book_display=None,
            is_edit=True,
            cancel_url=manage_list_url,
            is_post=is_post,
        )

    if book is None:
        return _render_book_not_found(request, ma_sach, manage_list_url, from_manage=True)

    book_display = build_book_display(book)
    existing_author_pks = [author.pk for author in book.tac_gia.all()]
    existing_category_pks = [category.pk for category in book.the_loai.all()]
    detail_url = _manage_detail_url(book.ma_sach)

    try:
        current_token = compute_book_identity_token(book.pk)
        catalog = _load_book_form_catalog()
    except DatabaseError:
        return _render_book_form_error(
            request,
            book_display=book_display,
            is_edit=True,
            cancel_url=detail_url,
            is_post=is_post,
        )

    def _render_stale_update(message: str = BOOK_STALE_MESSAGE):
        messages.error(request, message)
        try:
            refreshed = get_books_base_queryset().filter(pk=ma_sach).first()
            if refreshed is None:
                return _render_book_not_found(request, ma_sach, manage_list_url, from_manage=True)
            fresh_token = compute_book_identity_token(refreshed.pk)
            fresh_form = BookForm(
                instance=refreshed,
                existing_author_pks=[author.pk for author in refreshed.tac_gia.all()],
                existing_category_pks=[
                    category.pk for category in refreshed.the_loai.all()
                ],
                catalog=catalog,
                book_token=fresh_token,
            )
        except DatabaseError:
            return _render_book_form_error(
                request,
                book_display=None,
                is_edit=True,
                cancel_url=manage_list_url,
                is_post=True,
                save_error_recorded=True,
            )
        return _render_book_form_safe(
            request,
            {
                "form": fresh_form,
                "book": build_book_display(refreshed),
                "is_edit": True,
                "cancel_url": _manage_detail_url(refreshed.ma_sach),
                "load_error": "",
                "load_error_messages": [],
            },
            is_post=True,
            save_error_recorded=True,
        )

    expected_token = request.POST.get("book_token", "").strip() if is_post else ""
    if is_post and not tokens_match(current_token, expected_token):
        return _render_stale_update()

    book_is_discontinued = is_discontinued(book)

    try:
        form = BookForm(
            data=request.POST if is_post else None,
            instance=book,
            existing_author_pks=existing_author_pks,
            existing_category_pks=existing_category_pks,
            catalog=catalog,
            book_token=current_token,
        )
    except DatabaseError:
        return _render_book_form_error(
            request,
            book_display=book_display,
            is_edit=True,
            cancel_url=detail_url,
            is_post=is_post,
        )

    if is_post:
        try:
            is_valid = form.is_valid()
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
            save_error_recorded = True
            is_valid = False

        if is_valid:
            try:
                if book_is_discontinued:
                    updated_book = update_book(
                        book,
                        ten_sach=(
                            request.POST.get("ten_sach")
                            if "ten_sach" in request.POST
                            else UNSET
                        ),
                        isbn=(
                            request.POST.get("isbn")
                            if "isbn" in request.POST
                            else UNSET
                        ),
                        nam_xuat_ban=(
                            request.POST.get("nam_xuat_ban")
                            if "nam_xuat_ban" in request.POST
                            else UNSET
                        ),
                        gia_ban_hien_hanh=(
                            request.POST.get("gia_ban_hien_hanh")
                            if "gia_ban_hien_hanh" in request.POST
                            else UNSET
                        ),
                        mo_ta=form.cleaned_data["mo_ta"],
                        nha_xuat_ban=(
                            request.POST.get("nha_xuat_ban")
                            if "nha_xuat_ban" in request.POST
                            else UNSET
                        ),
                        authors=(
                            request.POST.getlist("tac_gia")
                            if "tac_gia" in request.POST
                            else UNSET
                        ),
                        categories=(
                            request.POST.getlist("the_loai")
                            if "the_loai" in request.POST
                            else UNSET
                        ),
                        expected_token=expected_token,
                        require_discontinued=True,
                    )
                else:
                    updated_book = update_book(
                        book,
                        ten_sach=form.cleaned_data["ten_sach"],
                        isbn=form.cleaned_data["isbn"],
                        nam_xuat_ban=form.cleaned_data["nam_xuat_ban"],
                        gia_ban_hien_hanh=form.cleaned_data["gia_ban_hien_hanh"],
                        mo_ta=form.cleaned_data["mo_ta"],
                        nha_xuat_ban=form.cleaned_data["nha_xuat_ban"],
                        authors=form.cleaned_data["tac_gia"],
                        categories=form.cleaned_data["the_loai"],
                        expected_token=expected_token,
                    )
            except Sach.DoesNotExist:
                return _render_book_not_found(request, ma_sach, manage_list_url, from_manage=True)
            except BookDiscontinuedEditError as exc:
                return _render_stale_update(str(exc))
            except BookStaleError:
                return _render_stale_update()
            except DuplicateISBNError as exc:
                form.add_error("isbn", str(exc))
            except InactiveCatalogError as exc:
                form.add_error(exc.field_name, str(exc))
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
                save_error_recorded = True
            else:
                messages.success(request, UPDATE_SUCCESS_MESSAGE)
                return redirect(_manage_detail_url(updated_book.ma_sach))

    context = {
        "form": form,
        "book": book_display,
        "is_edit": True,
        "cancel_url": detail_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return _render_book_form_safe(
        request, context, is_post=is_post, save_error_recorded=save_error_recorded
    )


@login_required
def book_discontinue(request, ma_sach: str):
    _require_book_manage_access(request)
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    manage_list_url = reverse("books:manage_list")
    try:
        book = get_books_base_queryset().filter(pk=ma_sach).first()
    except DatabaseError:
        if request.method == "POST":
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = LOAD_ERROR_MESSAGE
        return render(
            request,
            "books/book_discontinue.html",
            {
                "form": None,
                "book": None,
                "detail_url": manage_list_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    if book is None:
        return _render_book_not_found(request, ma_sach, manage_list_url, from_manage=True)

    detail_url = _manage_detail_url(book.ma_sach)
    is_post = request.method == "POST"
    try:
        current_token = compute_book_identity_token(book.pk)
    except DatabaseError:
        if is_post:
            messages.error(request, SAVE_ERROR_MESSAGE)
            load_error = ""
        else:
            load_error = LOAD_ERROR_MESSAGE
        return render(
            request,
            "books/book_discontinue.html",
            {
                "form": None,
                "book": None,
                "detail_url": manage_list_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    def _render_stale_discontinue():
        messages.error(request, BOOK_STALE_MESSAGE)
        try:
            refreshed = get_books_base_queryset().filter(pk=ma_sach).first()
            if refreshed is None:
                return _render_book_not_found(request, ma_sach, manage_list_url, from_manage=True)
            refreshed_detail = _manage_detail_url(refreshed.ma_sach)
            if is_discontinued(refreshed):
                return render(
                    request,
                    "books/book_discontinue.html",
                    {
                        "form": None,
                        "book": None,
                        "detail_url": refreshed_detail,
                        "load_error": "",
                        "load_error_messages": [],
                    },
                )
            fresh_token = compute_book_identity_token(refreshed.pk)
        except DatabaseError:
            return render(
                request,
                "books/book_discontinue.html",
                {
                    "form": None,
                    "book": None,
                    "detail_url": manage_list_url,
                    "load_error": "",
                    "load_error_messages": [],
                },
            )
        return render(
            request,
            "books/book_discontinue.html",
            {
                "form": BookDiscontinueForm(book_token=fresh_token),
                "book": build_book_display(refreshed),
                "detail_url": refreshed_detail,
                "load_error": "",
                "load_error_messages": [],
            },
        )

    expected_token = request.POST.get("book_token", "").strip() if is_post else ""
    if is_post and not tokens_match(current_token, expected_token):
        return _render_stale_discontinue()

    if is_discontinued(book):
        messages.warning(request, ALREADY_DISCONTINUED_MESSAGE)
        return redirect(detail_url)

    if is_post:
        form = BookDiscontinueForm(data=request.POST, book_token=current_token)
        if form.is_valid():
            try:
                discontinue_book(
                    book,
                    reason=form.cleaned_data["ly_do"],
                    user=request.user,
                    expected_token=expected_token,
                )
            except Sach.DoesNotExist:
                return _render_book_not_found(request, ma_sach, manage_list_url, from_manage=True)
            except BookStaleError:
                return _render_stale_discontinue()
            except BookAlreadyDiscontinuedError:
                messages.warning(request, ALREADY_DISCONTINUED_MESSAGE)
                return redirect(detail_url)
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
            else:
                messages.success(request, DISCONTINUE_SUCCESS_MESSAGE)
                return redirect(detail_url)
    else:
        form = BookDiscontinueForm(book_token=current_token)

    context = {
        "form": form,
        "book": build_book_display(book),
        "detail_url": detail_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return render(request, "books/book_discontinue.html", context)


def _render_book_delete_error(request, *, detail_url: str, load_error: str):
    return render(
        request,
        "books/book_delete.html",
        {
            "book": None,
            "confirm_token": "",
            "is_blocked": False,
            "blocked_messages": [],
            "detail_url": detail_url,
            "load_error": load_error,
            "load_error_messages": _error_messages_list(load_error),
        },
    )


def _load_delete_page_state(ma_sach: str) -> dict | None:
    """Fetch a book and compute delete confirmation state from one stock read."""
    book = get_books_base_queryset().filter(pk=ma_sach).first()
    if book is None:
        return None
    stock_quantity = get_book_stock_quantity(book)
    blockers = get_delete_blockers(book, stock_quantity=stock_quantity)
    is_blocked = bool(blockers)
    blocked_message = (
        format_delete_blocked_message(blockers, stock_quantity=stock_quantity)
        if is_blocked
        else ""
    )
    confirm_token = compute_book_delete_token(book)
    return {
        "book_display": build_book_display(book, stock_quantity=stock_quantity),
        "is_blocked": is_blocked,
        "blocked_message": blocked_message,
        "confirm_token": confirm_token,
        "detail_url": _manage_detail_url(book.ma_sach),
    }


@login_required
def book_delete(request, ma_sach: str):
    _require_book_delete_access(request)
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    manage_list_url = reverse("books:manage_list")
    if request.method == "GET":
        try:
            state = _load_delete_page_state(ma_sach)
        except DatabaseError:
            return _render_book_delete_error(
                request,
                detail_url=manage_list_url,
                load_error=LOAD_ERROR_MESSAGE,
            )
        if state is None:
            return _render_book_not_found(request, ma_sach, manage_list_url, from_manage=True)
        return render(
            request,
            "books/book_delete.html",
            {
                "book": state["book_display"],
                "confirm_token": state["confirm_token"],
                "is_blocked": state["is_blocked"],
                "blocked_messages": (
                    _error_messages_list(state["blocked_message"])
                    if state["is_blocked"]
                    else []
                ),
                "detail_url": state["detail_url"],
                "load_error": "",
                "load_error_messages": [],
            },
        )

    expected_token = request.POST.get("confirm_token", "").strip()
    failed_kind = ""
    blocked_exc: BookDeleteBlockedError | None = None
    try:
        delete_book(Sach(pk=ma_sach), user=request.user, expected_token=expected_token)
    except Sach.DoesNotExist:
        return _render_book_not_found(request, ma_sach, manage_list_url, from_manage=True)
    except BookDeleteStaleError as exc:
        failed_kind = "stale"
        messages.error(request, str(exc))
    except BookDeleteBlockedError as exc:
        failed_kind = "blocked"
        blocked_exc = exc
    except DatabaseError:
        failed_kind = "db"
        messages.error(request, SAVE_ERROR_MESSAGE)
    else:
        messages.success(request, DELETE_SUCCESS_MESSAGE)
        return redirect(manage_list_url)

    # Re-read current DB state after any failed or refused POST so displayed
    # stock, button state, and refusal message all reflect one fresh snapshot.
    try:
        state = _load_delete_page_state(ma_sach)
    except DatabaseError:
        if blocked_exc is not None:
            messages.error(request, str(blocked_exc) or DELETE_BLOCKED_MESSAGE)
        return _render_book_delete_error(
            request,
            detail_url=manage_list_url,
            load_error="" if failed_kind == "db" else LOAD_ERROR_MESSAGE,
        )
    if state is None:
        return _render_book_not_found(request, ma_sach, manage_list_url, from_manage=True)

    is_blocked = state["is_blocked"]
    show_inline_blocked = is_blocked
    if blocked_exc is not None:
        show_inline_blocked = False
        if state["is_blocked"]:
            messages.error(request, state["blocked_message"])
        elif blocked_exc.is_stock_only:
            messages.error(request, DELETE_STALE_MESSAGE)
        else:
            is_blocked = True
            messages.error(request, DELETE_BLOCKED_MESSAGE)

    return render(
        request,
        "books/book_delete.html",
        {
            "book": state["book_display"],
            "confirm_token": state["confirm_token"],
            "is_blocked": is_blocked,
            "blocked_messages": (
                _error_messages_list(state["blocked_message"])
                if show_inline_blocked
                else []
            ),
            "detail_url": state["detail_url"],
            "load_error": "",
            "load_error_messages": [],
        },
    )


@login_required
@require_http_methods(["GET"])
def book_detail(request, ma_sach: str):
    user_roles = _require_book_access(request)
    has_manage_role = can_manage_books(user_roles)
    back_url = _build_back_url(
        request.GET,
        can_manage=has_manage_role,
        allow_status=can_view_discontinued(user_roles),
    )
    # Management actions are only offered when the detail page is opened from
    # the book management flow (CN07); from book search (CN06) it is read-only.
    opened_from_manage = request.GET.get("source") == "manage"
    can_manage = has_manage_role and opened_from_manage
    can_delete = can_delete_books(user_roles) and opened_from_manage
    section_title = "Quản lý sách" if can_manage else "Tra cứu sách"

    try:
        book = get_books_base_queryset().filter(pk=ma_sach).first()
    except DatabaseError:
        context = {
            "book": None,
            "back_url": back_url,
            "section_title": section_title,
            "can_manage": can_manage,
            "can_delete": can_delete,
            "edit_url": None,
            "discontinue_url": None,
            "delete_url": None,
            "load_error": LOAD_ERROR_MESSAGE,
            "load_error_messages": _error_messages_list(LOAD_ERROR_MESSAGE),
        }
        return render(request, "books/book_detail.html", context)

    if book is None:
        return _render_book_not_found(
            request, ma_sach, back_url, from_manage=can_manage
        )

    discontinued = is_discontinued(book)
    if discontinued and not can_view_discontinued(user_roles):
        raise PermissionDenied("Bạn không có quyền xem thông tin sách ngừng kinh doanh.")

    context = {
        "book": build_book_display(book),
        "back_url": back_url,
        "section_title": section_title,
        "can_manage": can_manage,
        "can_delete": can_delete,
        "edit_url": (
            reverse("books:update", kwargs={"ma_sach": book.ma_sach})
            if can_manage
            else None
        ),
        "discontinue_url": (
            reverse("books:discontinue", kwargs={"ma_sach": book.ma_sach})
            if can_manage and not discontinued
            else None
        ),
        "delete_url": (
            reverse("books:delete", kwargs={"ma_sach": book.ma_sach})
            if can_delete
            else None
        ),
        "load_error": "",
        "load_error_messages": [],
    }
    return render(request, "books/book_detail.html", context)
