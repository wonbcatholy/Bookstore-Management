"""Views for CN06 – Tra cứu sách and CN07 – Quản lý thông tin sách."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.http import HttpResponseNotAllowed, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.books.forms import BookDiscontinueForm, BookForm, BookSearchForm
from apps.books.models import Sach
from apps.books.search import (
    COMBINE_AND,
    DEFAULT_LIST_LIMIT,
    EMPTY_SCOPE_MESSAGE,
    LOAD_ERROR_MESSAGE,
    NO_RESULTS_MESSAGE,
    STOCK_PLACEHOLDER,
    BookSearchCriteria,
    build_book_display,
    can_access_books,
    can_view_discontinued,
    get_books_base_queryset,
    get_category_choices,
    is_discontinued,
    query_books,
)
from apps.books.services import (
    ALREADY_DISCONTINUED_MESSAGE,
    CREATE_SUCCESS_MESSAGE,
    DELETE_BLOCKED_MESSAGE,
    DELETE_SUCCESS_MESSAGE,
    DISCONTINUE_SUCCESS_MESSAGE,
    SAVE_ERROR_MESSAGE,
    UPDATE_SUCCESS_MESSAGE,
    BookAlreadyDiscontinuedError,
    BookDeleteBlockedError,
    DuplicateISBNError,
    InactiveCatalogError,
    can_delete_books,
    can_manage_books,
    create_book,
    delete_book,
    discontinue_book,
    get_delete_blockers,
    update_book,
)
from apps.common.context_processors import get_request_user_roles

SEARCH_PARAM_NAMES: tuple[str, ...] = tuple(BookSearchForm.base_fields.keys())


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


def _build_return_query(params) -> str:
    preserved = QueryDict(mutable=True)
    for key in SEARCH_PARAM_NAMES:
        value = params.get(key)
        if value is not None and value != "":
            preserved[key] = value
    return preserved.urlencode()


def _build_back_url(params, *, can_manage: bool = False) -> str:
    if can_manage and params.get("source") == "manage":
        base_url = reverse("books:manage_list")
    else:
        base_url = reverse("books:search")
    query_string = _build_return_query(params)
    return f"{base_url}?{query_string}" if query_string else base_url


def _render_book_not_found(request, ma_sach: str, back_url: str):
    return render(
        request,
        "books/book_not_found.html",
        {"ma_sach": ma_sach, "back_url": back_url},
        status=404,
    )


def _error_messages_list(message: str) -> list[dict[str, str]]:
    return [{"level_tag": "error", "message": message}] if message else []


def _execute_book_search(
    request,
    user_roles: set[str],
    *,
    limit: int | None = DEFAULT_LIST_LIMIT,
) -> tuple[BookSearchForm, list[Sach], bool, bool, str, str]:
    is_submitted = any(key in request.GET for key in SEARCH_PARAM_NAMES)
    books: list[Sach] = []
    show_results = False
    is_search = False
    load_error = ""
    return_query = ""

    try:
        category_choices = get_category_choices()
    except DatabaseError:
        initial = {key: request.GET.get(key, "") for key in SEARCH_PARAM_NAMES}
        if not initial["ket_hop"]:
            initial["ket_hop"] = COMBINE_AND
        form = BookSearchForm(category_choices=[], initial=initial)
        load_error = LOAD_ERROR_MESSAGE
        return form, books, show_results, is_search, load_error, return_query

    if is_submitted:
        form = BookSearchForm(data=request.GET, category_choices=category_choices)
        if form.is_valid():
            criteria = form.to_criteria()
            return_query = (
                _build_return_query(form.data) if criteria.has_conditions else ""
            )
        else:
            criteria = None
    else:
        form = BookSearchForm(
            category_choices=category_choices,
            initial={"ket_hop": COMBINE_AND},
        )
        criteria = BookSearchCriteria()

    if criteria is not None:
        is_search = criteria.has_conditions
        try:
            if limit == DEFAULT_LIST_LIMIT:
                books = query_books(user_roles, criteria)
            else:
                books = query_books(user_roles, criteria, limit=limit)
        except DatabaseError:
            load_error = LOAD_ERROR_MESSAGE
        else:
            show_results = True

    return form, books, show_results, is_search, load_error, return_query


@login_required
@require_http_methods(["GET"])
def book_search(request):
    user_roles = _require_book_access(request)
    form, books, show_results, is_search, load_error, return_query = (
        _execute_book_search(request, user_roles)
    )

    book_rows: list[dict] = []
    for book in books:
        detail_url = reverse("books:detail", kwargs={"ma_sach": book.ma_sach})
        if return_query:
            detail_url = f"{detail_url}?{return_query}"
        book_rows.append(build_book_display(book, detail_url=detail_url))

    context = {
        "form": form,
        "book_rows": book_rows,
        "result_count": len(book_rows),
        "show_results": show_results,
        "is_search": is_search,
        "default_limit": DEFAULT_LIST_LIMIT,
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

    can_delete = can_delete_books(user_roles)
    form, books, show_results, is_search, load_error, return_query = (
        _execute_book_search(request, user_roles, limit=None)
    )
    detail_query = f"source=manage&{return_query}" if return_query else "source=manage"

    book_rows: list[dict] = []
    for book in books:
        detail_url = (
            f"{reverse('books:detail', kwargs={'ma_sach': book.ma_sach})}?{detail_query}"
        )
        row = build_book_display(book, detail_url=detail_url)
        row["edit_url"] = reverse("books:update", kwargs={"ma_sach": book.ma_sach})
        row["discontinue_url"] = (
            None
            if row["is_discontinued"]
            else reverse("books:discontinue", kwargs={"ma_sach": book.ma_sach})
        )
        row["delete_url"] = (
            reverse("books:delete", kwargs={"ma_sach": book.ma_sach})
            if can_delete
            else None
        )
        book_rows.append(row)

    context = {
        "form": form,
        "book_rows": book_rows,
        "result_count": len(book_rows),
        "show_results": show_results,
        "is_search": is_search,
        "can_delete": can_delete,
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
    if request.method == "POST":
        form = BookForm(data=request.POST)
        try:
            is_valid = form.is_valid()
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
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
            else:
                messages.success(request, CREATE_SUCCESS_MESSAGE)
                return redirect("books:detail", ma_sach=book.ma_sach)
    else:
        form = BookForm()

    context = {
        "form": form,
        "book": None,
        "is_edit": False,
        "stock_placeholder": STOCK_PLACEHOLDER,
        "cancel_url": cancel_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return render(request, "books/book_form.html", context)


@login_required
def book_update(request, ma_sach: str):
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
            "books/book_form.html",
            {
                "form": None,
                "book": None,
                "is_edit": True,
                "stock_placeholder": STOCK_PLACEHOLDER,
                "cancel_url": manage_list_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    if book is None:
        return _render_book_not_found(request, ma_sach, manage_list_url)

    existing_author_pks = [author.pk for author in book.tac_gia.all()]
    existing_category_pks = [category.pk for category in book.the_loai.all()]
    detail_url = reverse("books:detail", kwargs={"ma_sach": book.ma_sach})

    if request.method == "POST":
        form = BookForm(
            data=request.POST,
            instance=book,
            existing_author_pks=existing_author_pks,
            existing_category_pks=existing_category_pks,
        )
        try:
            is_valid = form.is_valid()
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
            is_valid = False

        if is_valid:
            try:
                updated_book = update_book(
                    book,
                    ten_sach=form.cleaned_data["ten_sach"],
                    isbn=form.cleaned_data["isbn"],
                    nam_xuat_ban=form.cleaned_data["nam_xuat_ban"],
                    gia_ban_hien_hanh=(
                        None
                        if is_discontinued(book)
                        else form.cleaned_data["gia_ban_hien_hanh"]
                    ),
                    mo_ta=form.cleaned_data["mo_ta"],
                    nha_xuat_ban=form.cleaned_data["nha_xuat_ban"],
                    authors=form.cleaned_data["tac_gia"],
                    categories=form.cleaned_data["the_loai"],
                )
            except Sach.DoesNotExist:
                return _render_book_not_found(request, ma_sach, manage_list_url)
            except DuplicateISBNError as exc:
                form.add_error("isbn", str(exc))
            except InactiveCatalogError as exc:
                form.add_error(exc.field_name, str(exc))
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
            else:
                messages.success(request, UPDATE_SUCCESS_MESSAGE)
                return redirect("books:detail", ma_sach=updated_book.ma_sach)
    else:
        form = BookForm(
            instance=book,
            existing_author_pks=existing_author_pks,
            existing_category_pks=existing_category_pks,
        )

    context = {
        "form": form,
        "book": build_book_display(book),
        "is_edit": True,
        "stock_placeholder": STOCK_PLACEHOLDER,
        "cancel_url": detail_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return render(request, "books/book_form.html", context)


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
        return _render_book_not_found(request, ma_sach, manage_list_url)

    detail_url = reverse("books:detail", kwargs={"ma_sach": book.ma_sach})
    if is_discontinued(book):
        messages.warning(request, ALREADY_DISCONTINUED_MESSAGE)
        return redirect(detail_url)

    if request.method == "POST":
        form = BookDiscontinueForm(data=request.POST)
        if form.is_valid():
            try:
                discontinue_book(
                    book,
                    reason=form.cleaned_data["ly_do"],
                    user=request.user,
                )
            except Sach.DoesNotExist:
                return _render_book_not_found(request, ma_sach, manage_list_url)
            except BookAlreadyDiscontinuedError:
                messages.warning(request, ALREADY_DISCONTINUED_MESSAGE)
                return redirect(detail_url)
            except DatabaseError:
                messages.error(request, SAVE_ERROR_MESSAGE)
            else:
                messages.success(request, DISCONTINUE_SUCCESS_MESSAGE)
                return redirect(detail_url)
    else:
        form = BookDiscontinueForm()

    context = {
        "form": form,
        "book": build_book_display(book),
        "detail_url": detail_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return render(request, "books/book_discontinue.html", context)


@login_required
def book_delete(request, ma_sach: str):
    _require_book_delete_access(request)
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
            "books/book_delete.html",
            {
                "book": None,
                "is_blocked": False,
                "blocked_messages": [],
                "detail_url": manage_list_url,
                "load_error": load_error,
                "load_error_messages": _error_messages_list(load_error),
            },
        )

    if book is None:
        return _render_book_not_found(request, ma_sach, manage_list_url)

    detail_url = reverse("books:detail", kwargs={"ma_sach": book.ma_sach})
    is_blocked = False
    if request.method == "POST":
        try:
            delete_book(book, user=request.user)
        except Sach.DoesNotExist:
            return _render_book_not_found(request, ma_sach, manage_list_url)
        except BookDeleteBlockedError:
            is_blocked = True
            messages.error(request, DELETE_BLOCKED_MESSAGE)
        except DatabaseError:
            messages.error(request, SAVE_ERROR_MESSAGE)
        else:
            messages.success(request, DELETE_SUCCESS_MESSAGE)
            return redirect(manage_list_url)
    else:
        try:
            is_blocked = bool(get_delete_blockers(book))
        except DatabaseError:
            return render(
                request,
                "books/book_delete.html",
                {
                    "book": None,
                    "is_blocked": False,
                    "blocked_messages": [],
                    "detail_url": detail_url,
                    "load_error": LOAD_ERROR_MESSAGE,
                    "load_error_messages": _error_messages_list(LOAD_ERROR_MESSAGE),
                },
            )

    context = {
        "book": build_book_display(book),
        "is_blocked": is_blocked,
        "blocked_messages": (
            _error_messages_list(DELETE_BLOCKED_MESSAGE)
            if is_blocked and request.method == "GET"
            else []
        ),
        "detail_url": detail_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return render(request, "books/book_delete.html", context)


@login_required
@require_http_methods(["GET"])
def book_detail(request, ma_sach: str):
    user_roles = _require_book_access(request)
    can_manage = can_manage_books(user_roles)
    can_delete = can_delete_books(user_roles)
    back_url = _build_back_url(request.GET, can_manage=can_manage)

    try:
        book = get_books_base_queryset().filter(pk=ma_sach).first()
    except DatabaseError:
        context = {
            "book": None,
            "back_url": back_url,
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
        return _render_book_not_found(request, ma_sach, back_url)

    discontinued = is_discontinued(book)
    if discontinued and not can_view_discontinued(user_roles):
        raise PermissionDenied("Bạn không có quyền xem thông tin sách ngừng kinh doanh.")

    context = {
        "book": build_book_display(book),
        "back_url": back_url,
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
