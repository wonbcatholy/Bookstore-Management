"""Query scoping, normalization, filtering, and presentation helpers for CN06 book search."""

from dataclasses import dataclass, replace
import unicodedata

from django.db.models import Prefetch, QuerySet

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.models import Sach, TacGia, TheLoai, TrangThaiKinhDoanh
from apps.inventory.models import TonKho

ALLOWED_ROLES: frozenset[str] = frozenset({ADMIN, SALES, INVENTORY})
DISCONTINUED_VISIBLE_ROLES: frozenset[str] = frozenset({ADMIN, INVENTORY})

# Stand-in for "most recently added" until Sach includes a creation timestamp.
DEFAULT_BOOK_ORDERING: tuple[str, ...] = ("-ma_sach",)

SORT_PARAM_NAME = "sap_xep"
SORT_DEFAULT = ""
SORT_CODE_ASC = "ma_asc"
SORT_TITLE_ASC = "ten_asc"
SORT_TITLE_DESC = "ten_desc"
SORT_PRICE_ASC = "gia_asc"
SORT_PRICE_DESC = "gia_desc"
SORT_YEAR_DESC = "nam_desc"
SORT_YEAR_ASC = "nam_asc"

SORT_CHOICES: tuple[tuple[str, str], ...] = (
    (SORT_DEFAULT, "Mới thêm gần nhất"),
    (SORT_CODE_ASC, "Mã sách tăng dần"),
    (SORT_TITLE_ASC, "Tên sách A → Z"),
    (SORT_TITLE_DESC, "Tên sách Z → A"),
    (SORT_PRICE_ASC, "Giá bán thấp → cao"),
    (SORT_PRICE_DESC, "Giá bán cao → thấp"),
    (SORT_YEAR_DESC, "Năm xuất bản mới → cũ"),
    (SORT_YEAR_ASC, "Năm xuất bản cũ → mới"),
)
SORT_LABELS: dict[str, str] = dict(SORT_CHOICES)
DB_SORT_ORDERINGS: dict[str, tuple[str, ...]] = {
    SORT_DEFAULT: DEFAULT_BOOK_ORDERING,
    SORT_CODE_ASC: ("ma_sach",),
    SORT_PRICE_ASC: ("gia_ban_hien_hanh", "ma_sach"),
    SORT_PRICE_DESC: ("-gia_ban_hien_hanh", "ma_sach"),
    SORT_YEAR_DESC: ("-nam_xuat_ban", "ma_sach"),
    SORT_YEAR_ASC: ("nam_xuat_ban", "ma_sach"),
}

COMBINE_AND = "AND"
COMBINE_OR = "OR"
COMBINE_MODE_CHOICES: tuple[tuple[str, str], ...] = (
    (COMBINE_AND, "Tất cả (AND)"),
    (COMBINE_OR, "Bất kỳ (OR)"),
)

STATUS_PARAM_NAME = "trang_thai"
STATUS_FILTER_CHOICES: tuple[tuple[str, str], ...] = tuple(TrangThaiKinhDoanh.choices)

EMPTY_FIELD_PLACEHOLDER = "—"

EMPTY_SCOPE_MESSAGE = "Chưa có sách nào để hiển thị."
NO_RESULTS_MESSAGE = "Không tìm thấy sách phù hợp."
LOAD_ERROR_MESSAGE = "Không thể tải dữ liệu sách. Vui lòng thử lại."

AUTHORS_PREFETCH = Prefetch(
    "tac_gia",
    queryset=TacGia.objects.order_by("ten_tac_gia", "ma_tac_gia"),
)
CATEGORIES_PREFETCH = Prefetch(
    "the_loai",
    queryset=TheLoai.objects.order_by("ten_the_loai", "ma_the_loai"),
)


@dataclass(frozen=True)
class BookSearchCriteria:
    """Validated search parameters for filtering visible books."""

    raw_keyword: str = ""
    the_loai: tuple[str, ...] = ()
    gia_tu: int | None = None
    gia_den: int | None = None
    trang_thai: tuple[str, ...] = ()
    ket_hop: str = COMBINE_AND
    sap_xep: str = SORT_DEFAULT

    @property
    def normalized_keyword(self) -> str:
        return normalize_search_text(self.raw_keyword)

    @property
    def has_keyword(self) -> bool:
        return bool(self.raw_keyword)

    @property
    def has_category(self) -> bool:
        return bool(self.the_loai)

    @property
    def has_price_range(self) -> bool:
        return self.gia_tu is not None or self.gia_den is not None

    @property
    def has_status(self) -> bool:
        return bool(self.trang_thai)

    @property
    def has_conditions(self) -> bool:
        return (
            self.has_keyword
            or self.has_category
            or self.has_price_range
            or self.has_status
        )

    @property
    def has_custom_sort(self) -> bool:
        return self.sap_xep != SORT_DEFAULT and self.sap_xep in SORT_LABELS


def can_access_books(user_roles: set[str]) -> bool:
    """Return True when ``user_roles`` includes at least one role permitted for CN06."""
    return bool(user_roles & ALLOWED_ROLES)


def can_view_discontinued(user_roles: set[str]) -> bool:
    """Return True when ``user_roles`` may inspect discontinued books."""
    return bool(user_roles & DISCONTINUED_VISIBLE_ROLES)


def normalize_search_text(value: str) -> str:
    """Normalize text for case- and Vietnamese-diacritics-insensitive substring search."""
    decomposed = unicodedata.normalize("NFD", value)
    without_marks = "".join(
        char for char in decomposed if unicodedata.category(char) != "Mn"
    )
    folded = without_marks.replace("đ", "d").replace("Đ", "d").casefold()
    return " ".join(folded.split())


def format_vnd(amount: int) -> str:
    """Format an integer VNĐ amount with dot thousands separators."""
    return f"{amount:,}".replace(",", ".") + " ₫"


def format_stock(quantity: int) -> str:
    """Format an integer stock quantity with Vietnamese dot thousands separators."""
    return f"{quantity:,}".replace(",", ".")


def get_book_stock_quantity(book: Sach) -> int:
    """Return stock quantity for ``book``, defaulting to 0 when ``TonKho`` is absent.

    Reads the reverse ``ton_kho`` relation directly so querysets created with
    ``select_related("ton_kho")`` issue no extra query, matching
    ``apps.inventory.services.lay_so_luong_ton`` for missing rows.
    """
    try:
        return book.ton_kho.so_luong_ton
    except TonKho.DoesNotExist:
        return 0


def get_category_choices() -> list[tuple[str, str]]:
    """Return all category primary keys and names regardless of usage status."""
    return list(
        TheLoai.objects.order_by("ten_the_loai", "ma_the_loai").values_list(
            "ma_the_loai", "ten_the_loai"
        )
    )


def get_books_base_queryset() -> QuerySet[Sach]:
    """Return the base ``Sach`` queryset with related data prefetched."""
    return (
        Sach.objects.select_related("nha_xuat_ban", "ton_kho")
        .prefetch_related(AUTHORS_PREFETCH, CATEGORIES_PREFETCH)
        .order_by(*DEFAULT_BOOK_ORDERING)
    )


def get_scoped_books_queryset(user_roles: set[str]) -> QuerySet[Sach]:
    """Return ``Sach`` records visible to ``user_roles`` in default display order."""
    queryset = get_books_base_queryset()
    if not can_view_discontinued(user_roles):
        queryset = queryset.exclude(
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        )
    return queryset


def matches_book(
    book: Sach,
    criteria: BookSearchCriteria,
    normalized_keyword: str | None = None,
) -> bool:
    """Evaluate validated search criteria against a prefetched ``Sach`` instance."""
    if criteria.has_status and book.trang_thai_kinh_doanh not in criteria.trang_thai:
        return False

    checks: list[bool] = []

    if criteria.has_keyword:
        needle = (
            criteria.normalized_keyword
            if normalized_keyword is None
            else normalized_keyword
        )
        if not needle:
            checks.append(False)
        else:
            haystacks = [book.ten_sach] + [
                author.ten_tac_gia for author in book.tac_gia.all()
            ]
            checks.append(
                any(needle in normalize_search_text(text) for text in haystacks)
            )

    if criteria.has_category:
        selected_categories = frozenset(criteria.the_loai)
        checks.append(
            any(
                category.ma_the_loai in selected_categories
                for category in book.the_loai.all()
            )
        )

    if criteria.has_price_range:
        price = book.gia_ban_hien_hanh
        above_min = criteria.gia_tu is None or price >= criteria.gia_tu
        below_max = criteria.gia_den is None or price <= criteria.gia_den
        checks.append(above_min and below_max)

    if not checks:
        return True
    if criteria.ket_hop == COMBINE_OR:
        return any(checks)
    return all(checks)


def get_sort_label(sort_key: str) -> str:
    """Return the Vietnamese display label for ``sort_key``, falling back to default."""
    return SORT_LABELS.get(sort_key, SORT_LABELS[SORT_DEFAULT])


def _sort_books_by_title(books: list[Sach], *, reverse: bool) -> list[Sach]:
    """Sort books by normalized Vietnamese title, breaking ties by ``ma_sach`` ascending."""
    ordered = sorted(books, key=lambda book: book.ma_sach)
    ordered.sort(
        key=lambda book: normalize_search_text(book.ten_sach),
        reverse=reverse,
    )
    return ordered


def get_unfiltered_books_queryset(
    user_roles: set[str], sort_key: str = SORT_DEFAULT
) -> QuerySet[Sach] | None:
    """Return the scoped queryset ordered in SQL for ``sort_key``, or None for title sorts."""
    resolved_sort = sort_key if sort_key in SORT_LABELS else SORT_DEFAULT
    db_ordering = DB_SORT_ORDERINGS.get(resolved_sort)
    if db_ordering is None:
        return None
    queryset = get_scoped_books_queryset(user_roles)
    if db_ordering != DEFAULT_BOOK_ORDERING:
        queryset = queryset.order_by(*db_ordering)
    return queryset


def query_books(
    user_roles: set[str],
    criteria: BookSearchCriteria,
) -> list[Sach]:
    """Return all visible books matching ``criteria`` in the requested order."""
    if criteria.has_status and not can_view_discontinued(user_roles):
        criteria = replace(criteria, trang_thai=())
    sort_key = criteria.sap_xep if criteria.sap_xep in SORT_LABELS else SORT_DEFAULT
    queryset = get_unfiltered_books_queryset(user_roles, sort_key)
    db_sorted = queryset is not None
    if queryset is None:
        queryset = get_scoped_books_queryset(user_roles)
    if criteria.has_status:
        queryset = queryset.filter(trang_thai_kinh_doanh__in=criteria.trang_thai)

    if not criteria.has_conditions:
        books = list(queryset)
        return (
            books
            if db_sorted
            else _sort_books_by_title(books, reverse=(sort_key == SORT_TITLE_DESC))
        )

    needle = criteria.normalized_keyword
    books = [book for book in queryset if matches_book(book, criteria, needle)]
    if not db_sorted:
        books = _sort_books_by_title(books, reverse=(sort_key == SORT_TITLE_DESC))
    return books


def is_discontinued(book: Sach) -> bool:
    """Return True when a book's business status is discontinued."""
    return book.trang_thai_kinh_doanh == TrangThaiKinhDoanh.NGUNG_KINH_DOANH


def build_book_display(
    book: Sach,
    detail_url: str | None = None,
    *,
    stock_quantity: int | None = None,
) -> dict:
    """Build display-ready fields for rendering a prefetched ``Sach`` in templates."""
    authors = [author.ten_tac_gia for author in book.tac_gia.all()]
    categories = [category.ten_the_loai for category in book.the_loai.all()]
    discontinued = is_discontinued(book)
    resolved_stock = (
        get_book_stock_quantity(book) if stock_quantity is None else stock_quantity
    )
    return {
        "ma_sach": book.ma_sach,
        "isbn": book.isbn,
        "ten_sach": book.ten_sach,
        "tac_gia_display": ", ".join(authors) if authors else EMPTY_FIELD_PLACEHOLDER,
        "the_loai_display": (
            ", ".join(categories) if categories else EMPTY_FIELD_PLACEHOLDER
        ),
        "nha_xuat_ban": book.nha_xuat_ban.ten_nha_xuat_ban,
        "nam_xuat_ban": book.nam_xuat_ban,
        "gia_ban_display": format_vnd(book.gia_ban_hien_hanh),
        "so_luong_ton": resolved_stock,
        "ton_kho_display": format_stock(resolved_stock),
        "trang_thai_label": book.get_trang_thai_kinh_doanh_display(),
        "is_discontinued": discontinued,
        "mo_ta": book.mo_ta or "",
        "detail_url": detail_url,
    }
