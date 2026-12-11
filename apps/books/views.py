"""Read-only views for CN06 – Tra cứu sách (book lookup and detail)."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.http import QueryDict
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.books.forms import BookSearchForm
from apps.books.search import (
    COMBINE_AND,
    DEFAULT_LIST_LIMIT,
    EMPTY_SCOPE_MESSAGE,
    LOAD_ERROR_MESSAGE,
    NO_RESULTS_MESSAGE,
    BookSearchCriteria,
    build_book_display,
    can_access_books,
    can_view_discontinued,
    get_books_base_queryset,
    get_category_choices,
    is_discontinued,
    query_books,
)
from apps.common.context_processors import get_request_user_roles

SEARCH_PARAM_NAMES: tuple[str, ...] = tuple(BookSearchForm.base_fields.keys())


def _require_book_access(request) -> set[str]:
    user_roles = get_request_user_roles(request)
    if not can_access_books(user_roles):
        raise PermissionDenied("Bạn không có quyền truy cập chức năng này.")
    return user_roles


def _build_return_query(params) -> str:
    preserved = QueryDict(mutable=True)
    for key in SEARCH_PARAM_NAMES:
        value = params.get(key)
        if value is not None and value != "":
            preserved[key] = value
    return preserved.urlencode()


def _build_back_url(params) -> str:
    base_url = reverse("books:search")
    query_string = _build_return_query(params)
    return f"{base_url}?{query_string}" if query_string else base_url


@login_required
@require_http_methods(["GET"])
def book_search(request):
    user_roles = _require_book_access(request)
    is_submitted = any(key in request.GET for key in SEARCH_PARAM_NAMES)

    book_rows: list[dict] = []
    show_results = False
    is_search = False
    load_error = ""

    try:
        category_choices = get_category_choices()
    except DatabaseError:
        initial = {key: request.GET.get(key, "") for key in SEARCH_PARAM_NAMES}
        if not initial["ket_hop"]:
            initial["ket_hop"] = COMBINE_AND
        form = BookSearchForm(category_choices=[], initial=initial)
        load_error = LOAD_ERROR_MESSAGE
    else:
        if is_submitted:
            form = BookSearchForm(data=request.GET, category_choices=category_choices)
            if form.is_valid():
                criteria = form.to_criteria()
                return_query = (
                    _build_return_query(form.data) if criteria.has_conditions else ""
                )
            else:
                criteria = None
                return_query = ""
        else:
            form = BookSearchForm(
                category_choices=category_choices,
                initial={"ket_hop": COMBINE_AND},
            )
            criteria = BookSearchCriteria()
            return_query = ""

        if criteria is not None:
            is_search = criteria.has_conditions
            try:
                books = query_books(user_roles, criteria)
            except DatabaseError:
                load_error = LOAD_ERROR_MESSAGE
            else:
                for book in books:
                    detail_url = reverse(
                        "books:detail", kwargs={"ma_sach": book.ma_sach}
                    )
                    if return_query:
                        detail_url = f"{detail_url}?{return_query}"
                    book_rows.append(build_book_display(book, detail_url=detail_url))
                show_results = True

    context = {
        "form": form,
        "book_rows": book_rows,
        "result_count": len(book_rows),
        "show_results": show_results,
        "is_search": is_search,
        "default_limit": DEFAULT_LIST_LIMIT,
        "empty_message": NO_RESULTS_MESSAGE if is_search else EMPTY_SCOPE_MESSAGE,
        "load_error": load_error,
        "load_error_messages": (
            [{"level_tag": "error", "message": load_error}] if load_error else []
        ),
    }
    return render(request, "books/book_search.html", context)


@login_required
@require_http_methods(["GET"])
def book_detail(request, ma_sach: str):
    user_roles = _require_book_access(request)
    back_url = _build_back_url(request.GET)

    try:
        book = get_books_base_queryset().filter(pk=ma_sach).first()
    except DatabaseError:
        context = {
            "book": None,
            "back_url": back_url,
            "load_error": LOAD_ERROR_MESSAGE,
            "load_error_messages": [
                {"level_tag": "error", "message": LOAD_ERROR_MESSAGE}
            ],
        }
        return render(request, "books/book_detail.html", context)

    if book is None:
        return render(
            request,
            "books/book_not_found.html",
            {"ma_sach": ma_sach, "back_url": back_url},
            status=404,
        )

    if is_discontinued(book) and not can_view_discontinued(user_roles):
        raise PermissionDenied("Bạn không có quyền xem thông tin sách ngừng kinh doanh.")

    context = {
        "book": build_book_display(book),
        "back_url": back_url,
        "load_error": "",
        "load_error_messages": [],
    }
    return render(request, "books/book_detail.html", context)
