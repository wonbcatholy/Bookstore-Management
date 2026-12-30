"""Business rules and atomic write operations for CN07 book management."""

from collections import defaultdict
from collections.abc import Collection, Iterable
from contextvars import ContextVar
import hashlib
import json
import re
import secrets
from threading import Lock

from django.db import IntegrityError, transaction
from django.db.models import Value
from django.db.models.deletion import ProtectedError
from django.db.models.functions import Replace, Upper
from django.db.models.signals import post_delete
from django.utils import timezone

from apps.accounts.roles import ADMIN, INVENTORY
from apps.books.models import (
    NhaXuatBan,
    Sach,
    SachTacGia,
    SachTheLoai,
    TacGia,
    TheLoai,
    TrangThaiKinhDoanh,
    TrangThaiSuDung,
)
from apps.books.search import format_stock, is_discontinued
from apps.common.models import NhatKyThaoTac, record_audit_log
from apps.inventory.models import TonKho

MANAGE_ROLES: frozenset[str] = frozenset({ADMIN, INVENTORY})
DELETE_ROLES: frozenset[str] = frozenset({ADMIN})

BOOK_CODE_PATTERN = re.compile(r"^S([0-9]{6})$")
ISBN10_PATTERN = re.compile(r"^[0-9]{9}[0-9X]$")
ISBN13_PATTERN = re.compile(r"^[0-9]{13}$")
STRICT_INT_PATTERN = re.compile(r"^-?[0-9]+$")

MAX_CODE_GENERATION_ATTEMPTS = 10
MAX_BOOK_PRICE = 9_223_372_036_854_775_807
MAX_TITLE_LENGTH = 255
MAX_REASON_LENGTH = 255
MAX_YEAR_DIGITS = 4

AUDIT_OBJECT_BOOK = "Sach"
AUDIT_ACTION_DISCONTINUE = "NGUNG_KINH_DOANH"
AUDIT_ACTION_DELETE = "XOA"

ALLOWED_DELETE_THROUGH_MODELS = frozenset({SachTacGia, SachTheLoai})
UNSET: object = object()

CREATE_SUCCESS_MESSAGE = "Thêm sách thành công"
UPDATE_SUCCESS_MESSAGE = "Cập nhật sách thành công"
DISCONTINUE_SUCCESS_MESSAGE = "Ngừng kinh doanh sách thành công"
ALREADY_DISCONTINUED_MESSAGE = "Sách đã ngừng kinh doanh"
DELETE_SUCCESS_MESSAGE = "Xóa sách thành công"
DELETE_BLOCKED_MESSAGE = (
    "Không thể xóa sách vì sách đang có tồn kho hoặc dữ liệu nghiệp vụ liên quan."
)
DELETE_STALE_MESSAGE = (
    "Thông tin sách đã thay đổi hoặc không còn khớp với trang xác nhận. "
    "Vui lòng kiểm tra lại trước khi xóa."
)
BOOK_STALE_MESSAGE = (
    "Sách đã bị xóa hoặc được thay thế kể từ khi mở biểu mẫu. "
    "Vui lòng kiểm tra lại thông tin hiện tại."
)
BOOK_DISCONTINUED_EDIT_MESSAGE = (
    "Sách đã chuyển sang ngừng kinh doanh, chỉ được cập nhật mô tả. "
    "Vui lòng tải lại trang."
)
SAVE_ERROR_MESSAGE = "Thao tác không thành công. Vui lòng thử lại."
DUPLICATE_ISBN_MESSAGE = "ISBN đã tồn tại trong hệ thống."


class BookServiceError(Exception):
    """Base domain exception raised by book management operations."""


class DuplicateISBNError(BookServiceError):
    """Raised when saving a book conflicts with another book's normalized ISBN."""


class InactiveCatalogError(BookServiceError):
    """Raised when newly linking an author, category, or publisher that is inactive."""

    def __init__(self, field_name: str, items: list, message: str):
        super().__init__(message)
        self.field_name = field_name
        self.items = items


class BookAlreadyDiscontinuedError(BookServiceError):
    """Raised when attempting to discontinue a book that is already discontinued."""


class BookDeleteBlockedError(BookServiceError):
    """Raised when deleting a book that still has blocking related records."""

    def __init__(
        self,
        blockers: list[str],
        message: str = DELETE_BLOCKED_MESSAGE,
        *,
        stock_quantity: int = 0,
    ):
        super().__init__(message)
        self.blockers = blockers
        self.stock_quantity = stock_quantity

    @property
    def is_stock_only(self) -> bool:
        stock_label = _get_stock_blocker_label()
        return (
            self.stock_quantity > 0
            and bool(self.blockers)
            and all(label == stock_label for label in self.blockers)
        )


class BookStaleError(BookServiceError):
    """Raised when a submitted form token no longer matches the target book."""


class BookDiscontinuedEditError(BookServiceError):
    """Raised when a full edit attempts to alter locked fields of a discontinued book."""


class BookDeleteStaleError(BookStaleError):
    """Raised when a delete confirmation no longer matches the stored book."""


_in_audited_delete: ContextVar[bool] = ContextVar("_in_audited_delete", default=False)
_untracked_delete_lock = Lock()
_untracked_delete_generations: dict[str, int] = defaultdict(int)


def _record_untracked_book_delete(sender, instance: Sach, **kwargs) -> None:
    """Track in-process ORM deletes that bypass ``delete_book``."""
    if _in_audited_delete.get():
        return
    with _untracked_delete_lock:
        _untracked_delete_generations[instance.pk] += 1


post_delete.connect(
    _record_untracked_book_delete,
    sender=Sach,
    dispatch_uid="books.record_untracked_book_delete",
)


def tokens_match(actual: str, expected: str) -> bool:
    """Compare two tokens in constant time without raising on non-ASCII input."""
    if not expected or not isinstance(expected, str):
        return False
    return secrets.compare_digest(
        actual.encode("utf-8"),
        expected.encode("utf-8", errors="surrogatepass"),
    )


def compute_book_identity_token(ma_sach: str) -> str:
    """Return a deletion-generation token identifying the current row for ``ma_sach``.

    Combines persisted ``XOA`` audit entries (shared across workers/restarts for
    normal audited deletions via ``delete_book``) with an in-process counter bumped
    only on untracked ORM deletions. Updating any field on the same book keeps the
    token unchanged, while deleting and reusing ``ma_sach`` rotates it.
    """
    delete_logs = NhatKyThaoTac.objects.filter(
        loai_doi_tuong=AUDIT_OBJECT_BOOK,
        ma_doi_tuong=ma_sach,
        hanh_dong=AUDIT_ACTION_DELETE,
    )
    delete_count = delete_logs.count()
    latest_delete_id = (
        delete_logs.order_by("-thoi_diem", "-ma_nhat_ky")
        .values_list("ma_nhat_ky", flat=True)
        .first()
        or ""
    )
    with _untracked_delete_lock:
        untracked_gen = _untracked_delete_generations.get(ma_sach, 0)
    payload = json.dumps(
        {
            "ma_sach": ma_sach,
            "delete_count": delete_count,
            "latest_delete_id": latest_delete_id,
            "untracked_gen": untracked_gen,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def can_manage_books(user_roles: set[str]) -> bool:
    """Return True when ``user_roles`` grants CN07 book management access."""
    return bool(user_roles & MANAGE_ROLES)


def can_delete_books(user_roles: set[str]) -> bool:
    """Return True when ``user_roles`` grants book deletion access (Admin only)."""
    return bool(user_roles & DELETE_ROLES)


def normalize_isbn(value: str) -> str:
    """Strip hyphens and whitespace from an ISBN string and uppercase ``X``."""
    return re.sub(r"[-\s]+", "", value).upper()


def is_valid_isbn10(normalized: str) -> bool:
    """Validate a normalized 10-character ISBN using modulo-11 weighting."""
    if not ISBN10_PATTERN.fullmatch(normalized):
        return False
    total = sum(
        (10 - index) * (10 if char == "X" else int(char))
        for index, char in enumerate(normalized)
    )
    return total % 11 == 0


def is_valid_isbn13(normalized: str) -> bool:
    """Validate a normalized 13-digit ISBN using alternating 1/3 weights."""
    if not ISBN13_PATTERN.fullmatch(normalized):
        return False
    total = sum(
        int(char) * (1 if index % 2 == 0 else 3)
        for index, char in enumerate(normalized)
    )
    return total % 10 == 0


def is_valid_isbn(value: str) -> bool:
    """Return True when ``value`` normalizes to a valid ISBN-10 or ISBN-13."""
    normalized = normalize_isbn(value)
    return is_valid_isbn10(normalized) or is_valid_isbn13(normalized)


def canonical_isbn(value: str) -> str:
    normalized = normalize_isbn(value)
    if is_valid_isbn10(normalized):
        prefix = "978" + normalized[:9]
        return prefix + str((-sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(prefix))) % 10)
    return normalized


def is_isbn_duplicate(
    normalized_isbn: str,
    *,
    exclude_ma_sach: str | None = None,
) -> bool:
    """Return True when another ``Sach`` shares the same normalized ISBN."""
    queryset = Sach.objects.annotate(
        normalized_isbn=Upper(
            Replace(Replace("isbn", Value("-"), Value("")), Value(" "), Value(""))
        )
    )
    canonical = canonical_isbn(normalized_isbn)
    legacy = canonical[3:12] if canonical.startswith("978") and len(canonical) == 13 else ""
    if legacy:
        legacy += "0123456789X"[(-sum((10-i)*int(c) for i,c in enumerate(legacy))) % 11]
    queryset = queryset.filter(normalized_isbn__in=[canonical, legacy] if legacy else [canonical])
    if exclude_ma_sach is not None:
        queryset = queryset.exclude(pk=exclude_ma_sach)
    return queryset.exists()


def find_inactive_items(
    items: Iterable,
    *,
    allowed_pks: Collection[str] = (),
) -> list:
    """Return inactive catalog objects whose primary key is not in ``allowed_pks``."""
    allowed = set(allowed_pks)
    return [
        item
        for item in items
        if item.trang_thai_su_dung != TrangThaiSuDung.DANG_SU_DUNG
        and item.pk not in allowed
    ]


def format_inactive_catalog_error(noun: str, items: Iterable) -> str:
    """Build a consistent Vietnamese AF-04 validation error referencing inactive items."""
    names = ", ".join(str(item) for item in items)
    return f"Không thể chọn {noun} ({names}) vì danh mục đã ngừng sử dụng."


def _ensure_catalog_links_allowed(
    *,
    nha_xuat_ban: NhaXuatBan,
    authors: Collection[TacGia],
    categories: Collection[TheLoai],
    allowed_publisher_pks: Collection[str] = (),
    allowed_author_pks: Collection[str] = (),
    allowed_category_pks: Collection[str] = (),
) -> None:
    inactive_publishers = find_inactive_items(
        [nha_xuat_ban], allowed_pks=allowed_publisher_pks
    )
    if inactive_publishers:
        raise InactiveCatalogError(
            "nha_xuat_ban",
            inactive_publishers,
            format_inactive_catalog_error("nhà xuất bản", inactive_publishers),
        )

    inactive_authors = find_inactive_items(authors, allowed_pks=allowed_author_pks)
    if inactive_authors:
        raise InactiveCatalogError(
            "tac_gia",
            inactive_authors,
            format_inactive_catalog_error("tác giả", inactive_authors),
        )

    inactive_categories = find_inactive_items(
        categories, allowed_pks=allowed_category_pks
    )
    if inactive_categories:
        raise InactiveCatalogError(
            "the_loai",
            inactive_categories,
            format_inactive_catalog_error("thể loại", inactive_categories),
        )


def generate_next_book_code() -> str:
    """Generate the next sequential ``S`` + 6-digit book code without collisions.

    Only existing codes strictly matching ``^S[0-9]{6}$`` advance the sequence
    (non-conforming codes such as seed ``S01`` are ignored).
    """
    existing_codes = set(
        Sach.objects.filter(ma_sach__startswith="S").values_list("ma_sach", flat=True)
    )
    max_number = 0
    for code in existing_codes:
        match = BOOK_CODE_PATTERN.fullmatch(code)
        if match:
            number = int(match.group(1))
            if number > max_number:
                max_number = number

    next_number = max_number + 1
    candidate = f"S{next_number:06d}"
    while candidate in existing_codes:
        next_number += 1
        candidate = f"S{next_number:06d}"
    return candidate


def _is_book_code_collision(ma_sach: str, exc: IntegrityError) -> bool:
    detail = str(exc)
    return (
        Sach.objects.filter(pk=ma_sach).exists()
        or "ma_sach" in detail
        or "sach_pkey" in detail
    )


def create_book(
    *,
    ten_sach: str,
    isbn: str,
    nam_xuat_ban: int,
    gia_ban_hien_hanh: int,
    mo_ta: str,
    nha_xuat_ban: NhaXuatBan,
    authors: Collection[TacGia],
    categories: Collection[TheLoai],
) -> Sach:
    """Create a new active book and its author/category links atomically."""
    normalized_isbn = canonical_isbn(isbn)
    _ensure_catalog_links_allowed(
        nha_xuat_ban=nha_xuat_ban,
        authors=authors,
        categories=categories,
    )

    for attempt in range(MAX_CODE_GENERATION_ATTEMPTS):
        ma_sach = generate_next_book_code()
        try:
            with transaction.atomic():
                book = Sach(
                    ma_sach=ma_sach,
                    ten_sach=ten_sach,
                    isbn=normalized_isbn,
                    nam_xuat_ban=nam_xuat_ban,
                    gia_ban_hien_hanh=gia_ban_hien_hanh,
                    mo_ta=mo_ta,
                    nha_xuat_ban=nha_xuat_ban,
                    trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
                )
                book.save(force_insert=True)
                book.tac_gia.set(authors)
                book.the_loai.set(categories)
                return book
        except IntegrityError as exc:
            if is_isbn_duplicate(normalized_isbn):
                raise DuplicateISBNError(DUPLICATE_ISBN_MESSAGE) from exc
            if attempt + 1 < MAX_CODE_GENERATION_ATTEMPTS and _is_book_code_collision(
                ma_sach, exc
            ):
                continue
            raise

    raise IntegrityError("Không thể sinh mã sách duy nhất sau nhiều lần thử.")


def _same_int_field(submitted: int | str | None, current: int) -> bool:
    """Compare a submitted integer or numeric string against ``current`` without overflow."""
    if isinstance(submitted, bool) or submitted is None:
        return False
    if isinstance(submitted, int):
        return submitted == current
    text = str(submitted).strip()
    if not text or not STRICT_INT_PATTERN.fullmatch(text):
        return False
    is_negative = text.startswith("-")
    digits = (text[1:] if is_negative else text).lstrip("0") or "0"
    normalized = f"-{digits}" if is_negative and digits != "0" else digits
    return normalized == str(current)


def _same_catalog_pks(submitted: Collection | None, existing_pks: set[str]) -> bool:
    """Return True when non-blank submitted catalog items match ``existing_pks`` without duplicates."""
    if submitted is None:
        return False
    cleaned: list[str] = []
    for item in submitted:
        if item is None:
            continue
        pk_text = str(item.pk) if hasattr(item, "pk") else str(item).strip()
        if pk_text:
            cleaned.append(pk_text)
    return len(cleaned) == len(existing_pks) and set(cleaned) == existing_pks


def _has_locked_field_changes(
    current_book: Sach,
    *,
    existing_author_pks: set[str],
    existing_category_pks: set[str],
    ten_sach: object,
    isbn: object,
    nam_xuat_ban: object,
    gia_ban_hien_hanh: object,
    nha_xuat_ban: object,
    authors: object,
    categories: object,
) -> bool:
    """Return True when any submitted field locked on a discontinued book differs from storage."""
    if ten_sach is not UNSET and (
        ten_sach is None or str(ten_sach).strip() != current_book.ten_sach.strip()
    ):
        return True
    if isbn is not UNSET and (
        isbn is None or normalize_isbn(str(isbn)) != normalize_isbn(current_book.isbn)
    ):
        return True
    if nam_xuat_ban is not UNSET and not _same_int_field(
        nam_xuat_ban, current_book.nam_xuat_ban
    ):
        return True
    if gia_ban_hien_hanh is not UNSET and not _same_int_field(
        gia_ban_hien_hanh, current_book.gia_ban_hien_hanh
    ):
        return True
    if nha_xuat_ban is not UNSET:
        submitted_publisher_pk = (
            str(nha_xuat_ban.pk)
            if isinstance(nha_xuat_ban, NhaXuatBan)
            else ("" if nha_xuat_ban is None else str(nha_xuat_ban).strip())
        )
        if submitted_publisher_pk != str(current_book.nha_xuat_ban_id):
            return True
    if authors is not UNSET and not _same_catalog_pks(authors, existing_author_pks):
        return True
    if categories is not UNSET and not _same_catalog_pks(
        categories, existing_category_pks
    ):
        return True
    return False


def update_book(
    book: Sach,
    *,
    ten_sach: str | None | object = UNSET,
    isbn: str | None | object = UNSET,
    nam_xuat_ban: int | str | None | object = UNSET,
    gia_ban_hien_hanh: int | str | None | object = UNSET,
    mo_ta: str,
    nha_xuat_ban: NhaXuatBan | str | None | object = UNSET,
    authors: Collection[TacGia | str] | None | object = UNSET,
    categories: Collection[TheLoai | str] | None | object = UNSET,
    expected_token: str,
    require_discontinued: bool = False,
) -> Sach:
    """Update book details and links atomically, allowing only ``mo_ta`` when discontinued.

    When the locked database row is discontinued, omitted locked fields (``UNSET``)
    are left untouched, matching submitted values are accepted, and any differing
    submitted locked field raises ``BookDiscontinuedEditError`` without saving.
    """
    normalized_isbn = ""
    try:
        with transaction.atomic():
            current_book = (
                Sach.objects.select_for_update().filter(pk=book.pk).first()
            )
            if current_book is None:
                raise Sach.DoesNotExist(f"Không tìm thấy sách {book.pk}.")
            if not tokens_match(
                compute_book_identity_token(current_book.pk), expected_token
            ):
                raise BookStaleError(BOOK_STALE_MESSAGE)

            if is_discontinued(current_book):
                existing_author_pks = (
                    set(
                        SachTacGia.objects.filter(sach_id=current_book.pk).values_list(
                            "tac_gia_id", flat=True
                        )
                    )
                    if authors is not UNSET
                    else set()
                )
                existing_category_pks = (
                    set(
                        SachTheLoai.objects.filter(sach_id=current_book.pk).values_list(
                            "the_loai_id", flat=True
                        )
                    )
                    if categories is not UNSET
                    else set()
                )
                if _has_locked_field_changes(
                    current_book,
                    existing_author_pks=existing_author_pks,
                    existing_category_pks=existing_category_pks,
                    ten_sach=ten_sach,
                    isbn=isbn,
                    nam_xuat_ban=nam_xuat_ban,
                    gia_ban_hien_hanh=gia_ban_hien_hanh,
                    nha_xuat_ban=nha_xuat_ban,
                    authors=authors,
                    categories=categories,
                ):
                    raise BookDiscontinuedEditError(BOOK_DISCONTINUED_EDIT_MESSAGE)
                current_book.mo_ta = mo_ta
                current_book.save(update_fields=["mo_ta"])
                return current_book

            if require_discontinued:
                raise BookStaleError(BOOK_STALE_MESSAGE)

            if any(
                value is UNSET
                for value in (
                    ten_sach,
                    isbn,
                    nam_xuat_ban,
                    gia_ban_hien_hanh,
                    nha_xuat_ban,
                    authors,
                    categories,
                )
            ):
                raise ValueError("Thiếu thông tin bắt buộc khi cập nhật sách đang kinh doanh.")

            existing_author_pks = set(
                SachTacGia.objects.filter(sach_id=current_book.pk).values_list(
                    "tac_gia_id", flat=True
                )
            )
            existing_category_pks = set(
                SachTheLoai.objects.filter(sach_id=current_book.pk).values_list(
                    "the_loai_id", flat=True
                )
            )
            normalized_isbn = canonical_isbn(isbn)
            _ensure_catalog_links_allowed(
                nha_xuat_ban=nha_xuat_ban,
                authors=authors,
                categories=categories,
                allowed_publisher_pks=(current_book.nha_xuat_ban_id,),
                allowed_author_pks=existing_author_pks,
                allowed_category_pks=existing_category_pks,
            )

            current_book.ten_sach = ten_sach
            current_book.isbn = normalized_isbn
            current_book.nam_xuat_ban = nam_xuat_ban
            current_book.mo_ta = mo_ta
            current_book.nha_xuat_ban = nha_xuat_ban
            update_fields = [
                "ten_sach",
                "isbn",
                "nam_xuat_ban",
                "mo_ta",
                "nha_xuat_ban",
            ]
            if gia_ban_hien_hanh is not None:
                current_book.gia_ban_hien_hanh = gia_ban_hien_hanh
                update_fields.append("gia_ban_hien_hanh")

            current_book.save(update_fields=update_fields)
            current_book.tac_gia.set(authors)
            current_book.the_loai.set(categories)
            return current_book
    except IntegrityError as exc:
        if normalized_isbn and is_isbn_duplicate(
            normalized_isbn, exclude_ma_sach=book.pk
        ):
            raise DuplicateISBNError(DUPLICATE_ISBN_MESSAGE) from exc
        raise


def build_book_snapshot(book: Sach) -> dict:
    """Return a JSON-serializable snapshot of a book for audit logging."""
    return {
        "ma_sach": book.ma_sach,
        "isbn": book.isbn,
        "ten_sach": book.ten_sach,
        "nam_xuat_ban": book.nam_xuat_ban,
        "gia_ban_hien_hanh": book.gia_ban_hien_hanh,
        "trang_thai_kinh_doanh": book.trang_thai_kinh_doanh,
        "mo_ta": book.mo_ta or "",
        "ma_nha_xuat_ban": book.nha_xuat_ban_id,
        "ten_nha_xuat_ban": book.nha_xuat_ban.ten_nha_xuat_ban,
        "tac_gia": list(
            book.tac_gia.order_by("ma_tac_gia").values_list("ma_tac_gia", flat=True)
        ),
        "the_loai": list(
            book.the_loai.order_by("ma_the_loai").values_list("ma_the_loai", flat=True)
        ),
    }


def discontinue_book(
    book: Sach,
    *,
    reason: str,
    user,
    expected_token: str,
) -> Sach:
    """Mark an active book as discontinued and record an audit log atomically."""
    clean_reason = reason.strip()
    if not clean_reason or len(clean_reason) > MAX_REASON_LENGTH:
        raise ValueError("Lý do ngừng kinh doanh không hợp lệ.")

    with transaction.atomic():
        current_book = Sach.objects.select_for_update().filter(pk=book.pk).first()
        if current_book is None:
            raise Sach.DoesNotExist(f"Không tìm thấy sách {book.pk}.")
        if not tokens_match(
            compute_book_identity_token(current_book.pk), expected_token
        ):
            raise BookStaleError(BOOK_STALE_MESSAGE)
        if is_discontinued(current_book):
            raise BookAlreadyDiscontinuedError(ALREADY_DISCONTINUED_MESSAGE)

        previous_status = current_book.trang_thai_kinh_doanh
        current_book.trang_thai_kinh_doanh = TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        current_book.save(update_fields=["trang_thai_kinh_doanh"])
        record_audit_log(
            loai_doi_tuong=AUDIT_OBJECT_BOOK,
            ma_doi_tuong=current_book.ma_sach,
            hanh_dong=AUDIT_ACTION_DISCONTINUE,
            ly_do=clean_reason,
            du_lieu_truoc={"trang_thai_kinh_doanh": previous_status},
            du_lieu_sau={
                "trang_thai_kinh_doanh": TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            },
            tai_khoan=user,
            thoi_diem=timezone.now(),
        )
        return current_book


def compute_book_delete_token(book: Sach) -> str:
    """Return a deterministic fingerprint binding a delete confirmation to a book."""
    payload = json.dumps(
        {
            "identity": compute_book_identity_token(book.pk),
            "ma_sach": book.ma_sach,
            "isbn": book.isbn,
            "ten_sach": book.ten_sach,
            "nam_xuat_ban": book.nam_xuat_ban,
            "gia_ban_hien_hanh": book.gia_ban_hien_hanh,
            "trang_thai_kinh_doanh": book.trang_thai_kinh_doanh,
            "mo_ta": book.mo_ta or "",
            "ma_nha_xuat_ban": book.nha_xuat_ban_id,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _get_stock_blocker_label() -> str:
    return str(TonKho._meta.verbose_name_plural or TonKho._meta.db_table)


def get_current_book_stock(ma_sach: str) -> int:
    """Return the persisted stock quantity for ``ma_sach`` (0 if no ``TonKho`` row)."""
    quantity = (
        TonKho._base_manager.filter(sach_id=ma_sach)
        .values_list("so_luong_ton", flat=True)
        .first()
    )
    return 0 if quantity is None else quantity


def format_delete_blocked_message(
    blockers: Collection[str], *, stock_quantity: int = 0
) -> str:
    """Return the Vietnamese refusal message for a blocked book deletion."""
    if stock_quantity > 0:
        formatted = format_stock(stock_quantity)
        stock_label = _get_stock_blocker_label()
        if any(label != stock_label for label in blockers):
            return (
                f"Không thể xóa: sách còn {formatted} cuốn tồn kho "
                "và dữ liệu nghiệp vụ liên quan."
            )
        return f"Không thể xóa: sách còn {formatted} cuốn tồn kho."
    return DELETE_BLOCKED_MESSAGE


def _build_protected_delete_error(
    exc: ProtectedError | IntegrityError,
) -> BookDeleteBlockedError:
    protected_objects = getattr(exc, "protected_objects", ()) or ()
    stock_quantity = 0
    has_other_objects = False
    for obj in protected_objects:
        if isinstance(obj, TonKho):
            stock_quantity = max(stock_quantity, obj.so_luong_ton)
        else:
            has_other_objects = True
    if stock_quantity > 0:
        stock_label = _get_stock_blocker_label()
        blockers = (
            [stock_label, "dữ liệu liên quan"] if has_other_objects else [stock_label]
        )
        return BookDeleteBlockedError(
            blockers,
            format_delete_blocked_message(blockers, stock_quantity=stock_quantity),
            stock_quantity=stock_quantity,
        )
    return BookDeleteBlockedError([])


def get_delete_blockers(
    book: Sach, *, stock_quantity: int | None = None
) -> list[str]:
    """Return labels of related records preventing ``book`` from being deleted.

    Inspects ``Sach._meta.related_objects`` generically so referencing tables
    (foreign keys, one-to-one links, and reverse many-to-many relations
    including auto-created through tables) block deletion automatically, while
    ignoring ``Sach``'s own author and category link tables (``SachTacGia``,
    ``SachTheLoai``) and allowing the book's own ``TonKho`` row when
    ``so_luong_ton == 0`` (deleted atomically alongside ``Sach``).

    When ``stock_quantity`` is provided, that snapshot is reused instead of
    issuing another query against ``TonKho``.
    """
    blockers: list[str] = []
    direct_relations = []
    m2m_relations = []
    for relation in Sach._meta.related_objects:
        if relation.many_to_many:
            m2m_relations.append(relation)
        else:
            direct_relations.append(relation)

    checked_fk_models = set(ALLOWED_DELETE_THROUGH_MODELS)
    for relation in direct_relations:
        related_model = relation.related_model
        if related_model in ALLOWED_DELETE_THROUGH_MODELS:
            continue
        checked_fk_models.add(related_model)
        if related_model is TonKho:
            has_stock = (
                stock_quantity > 0
                if stock_quantity is not None
                else related_model._base_manager.filter(
                    **{relation.field.name: book, "so_luong_ton__gt": 0}
                ).exists()
            )
            if has_stock:
                blockers.append(_get_stock_blocker_label())
            continue
        if related_model._base_manager.filter(**{relation.field.name: book}).exists():
            label = str(
                related_model._meta.verbose_name_plural
                or related_model._meta.db_table
            )
            blockers.append(label)

    for relation in m2m_relations:
        through = getattr(relation, "through", None)
        if through is not None and through in checked_fk_models:
            continue
        related_model = relation.related_model
        if related_model._base_manager.filter(**{relation.field.name: book}).exists():
            label = str(
                related_model._meta.verbose_name_plural
                or related_model._meta.db_table
            )
            blockers.append(label)

    return blockers


def delete_book(book: Sach, *, user, expected_token: str) -> None:
    """Delete a zero-stock, unreferenced book matching ``expected_token`` atomically."""
    stock_label = _get_stock_blocker_label()
    with transaction.atomic():
        # Lock TonKho before Sach to stay consistent with apps.inventory.services.
        ton_kho = (
            TonKho._base_manager.select_for_update()
            .filter(sach_id=book.pk)
            .first()
        )
        current_book = (
            Sach.objects.select_for_update()
            .select_related("nha_xuat_ban")
            .filter(pk=book.pk)
            .first()
        )
        if current_book is None:
            raise Sach.DoesNotExist(f"Không tìm thấy sách {book.pk}.")

        if ton_kho is None:
            ton_kho = (
                TonKho._base_manager.select_for_update()
                .filter(sach_id=current_book.pk)
                .first()
            )

        if not tokens_match(compute_book_delete_token(current_book), expected_token):
            raise BookDeleteStaleError(DELETE_STALE_MESSAGE)

        stock_quantity = ton_kho.so_luong_ton if ton_kho is not None else 0
        blockers = get_delete_blockers(current_book)
        if stock_quantity == 0 and stock_label in blockers:
            stock_quantity = get_current_book_stock(current_book.pk)
        if stock_quantity > 0 or blockers:
            effective_blockers = list(blockers)
            if stock_quantity > 0 and stock_label not in effective_blockers:
                effective_blockers.insert(0, stock_label)
            raise BookDeleteBlockedError(
                effective_blockers,
                format_delete_blocked_message(
                    effective_blockers, stock_quantity=stock_quantity
                ),
                stock_quantity=stock_quantity,
            )

        snapshot = build_book_snapshot(current_book)
        ma_sach = current_book.ma_sach
        reset_token = _in_audited_delete.set(True)
        try:
            if ton_kho is not None:
                deleted_rows, _ = TonKho._base_manager.filter(
                    pk=ton_kho.pk,
                    so_luong_ton=0,
                ).delete()
                if deleted_rows == 0:
                    latest_stock = get_current_book_stock(current_book.pk)
                    if latest_stock > 0:
                        raise BookDeleteBlockedError(
                            [stock_label],
                            format_delete_blocked_message(
                                [stock_label], stock_quantity=latest_stock
                            ),
                            stock_quantity=latest_stock,
                        )
            current_book.delete()
        except (ProtectedError, IntegrityError) as exc:
            raise _build_protected_delete_error(exc) from exc
        finally:
            _in_audited_delete.reset(reset_token)

        record_audit_log(
            loai_doi_tuong=AUDIT_OBJECT_BOOK,
            ma_doi_tuong=ma_sach,
            hanh_dong=AUDIT_ACTION_DELETE,
            ly_do=None,
            du_lieu_truoc=snapshot,
            du_lieu_sau=None,
            tai_khoan=user,
            thoi_diem=timezone.now(),
        )
