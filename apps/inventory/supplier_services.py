"""Queries, validation helpers, permissions, and atomic writes for CN09 suppliers."""

from collections import defaultdict
from contextvars import ContextVar
from datetime import timedelta
import hashlib
import json
import re
from threading import Lock

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import EmailValidator
from django.db import IntegrityError, models, transaction
from django.db.models import QuerySet
from django.db.models.deletion import ProtectedError
from django.db.models.signals import post_delete
from django.utils import timezone

from apps.accounts.roles import ADMIN, INVENTORY
from apps.books.catalog_services import format_audit_actor
from apps.books.search import normalize_search_text
from apps.books.services import (
    AUDIT_ACTION_DELETE,
    MAX_CODE_GENERATION_ATTEMPTS,
    MAX_REASON_LENGTH,
    SAVE_ERROR_MESSAGE,
    tokens_match,
)
from apps.common.models import NhatKyThaoTac, record_audit_log
from apps.inventory.models import NhaCungCap, TrangThaiHopTac

SUPPLIER_VIEW_ROLES: frozenset[str] = frozenset({ADMIN, INVENTORY})
SUPPLIER_MANAGE_ROLES: frozenset[str] = frozenset({ADMIN})

SUPPLIER_CODE_PREFIX = "NCC"
SUPPLIER_CODE_MIN_WIDTH = 2
SUPPLIER_CODE_PATTERN = re.compile(r"^NCC([0-9]+)$")

PHONE_SEPARATOR_PATTERN = re.compile(r"[\s.-]+")
PHONE_PATTERN = re.compile(r"^0[0-9]{9}$")

MAX_NAME_LENGTH = 255
MAX_ADDRESS_LENGTH = 255
MAX_EMAIL_LENGTH = 255
MAX_TAX_CODE_LENGTH = 64
MAX_KEYWORD_LENGTH = 255
SUPPLIER_ADDRESS_PREVIEW_LENGTH = 60

TAX_CODE_UNIQUE_CONSTRAINT_NAME = "unique_nha_cung_cap_ma_so_thue"

AUDIT_OBJECT_SUPPLIER = "NhaCungCap"
AUDIT_ACTION_DISCONTINUE = "NGUNG_HOP_TAC"
AUDIT_ACTION_REACTIVATE = "HOP_TAC_LAI"
STATUS_AUDIT_ACTIONS: tuple[str, str] = (
    AUDIT_ACTION_DISCONTINUE,
    AUDIT_ACTION_REACTIVATE,
)
STATUS_AUDIT_ACTION_LABELS: dict[str, str] = {
    AUDIT_ACTION_DISCONTINUE: "Ngừng hợp tác",
    AUDIT_ACTION_REACTIVATE: "Hợp tác lại",
}

EMPTY_SUPPLIER_MESSAGE = "Chưa có nhà cung cấp."
NO_MATCH_SUPPLIER_MESSAGE = "Không tìm thấy nhà cung cấp phù hợp."
SUPPLIER_NOT_FOUND_MESSAGE = "Không tìm thấy nhà cung cấp"
SUPPLIER_LOAD_ERROR_MESSAGE = "Không thể tải dữ liệu nhà cung cấp. Vui lòng thử lại."

INVALID_PHONE_MESSAGE = "Số điện thoại phải gồm 10 chữ số, bắt đầu bằng 0."
INVALID_EMAIL_MESSAGE = "Vui lòng nhập đúng địa chỉ email, ví dụ ten@example.com."
DUPLICATE_TAX_CODE_MESSAGE = "Mã số thuế đã tồn tại."
TAX_CODE_LOCKED_MESSAGE = (
    "Không được thay đổi mã số thuế của nhà cung cấp đã phát sinh phiếu nhập."
)

CREATE_SUCCESS_MESSAGE = "Thêm nhà cung cấp thành công"
UPDATE_SUCCESS_MESSAGE = "Cập nhật nhà cung cấp thành công"
DISCONTINUE_SUCCESS_MESSAGE = "Ngừng hợp tác nhà cung cấp thành công"
REACTIVATE_SUCCESS_MESSAGE = "Hợp tác lại nhà cung cấp thành công"
ALREADY_DISCONTINUED_MESSAGE = "Nhà cung cấp đã ngừng hợp tác"
ALREADY_ACTIVE_MESSAGE = "Nhà cung cấp đang hợp tác"
DELETE_SUCCESS_MESSAGE = "Xóa nhà cung cấp thành công"
DELETE_BLOCKED_MESSAGE = "Nhà cung cấp đang được sử dụng nên chưa thể xóa."

SUPPLIER_STALE_MESSAGE = (
    "Nhà cung cấp đã bị xóa hoặc được thay thế kể từ khi mở biểu mẫu. "
    "Vui lòng tải lại và kiểm tra thông tin hiện tại."
)
SUPPLIER_DELETE_STALE_MESSAGE = (
    "Thông tin nhà cung cấp đã thay đổi hoặc không còn khớp với trang xác nhận. "
    "Vui lòng tải lại và kiểm tra trước khi xóa."
)

_EMAIL_VALIDATOR = EmailValidator(message=INVALID_EMAIL_MESSAGE)


class SupplierServiceError(Exception):
    """Base domain exception for supplier management operations."""


class DuplicateTaxCodeError(SupplierServiceError):
    """Raised when ``ma_so_thue`` duplicates another supplier's tax code."""


class TaxCodeLockedError(SupplierServiceError):
    """Raised when modifying ``ma_so_thue`` on a supplier referenced by business data."""

    def __init__(
        self,
        message: str = TAX_CODE_LOCKED_MESSAGE,
        *,
        current_tax_code: str | None = None,
    ):
        super().__init__(message)
        self.current_tax_code = current_tax_code


class SupplierInvalidStatusTransitionError(SupplierServiceError):
    """Raised when discontinuing an inactive supplier or reactivating an active one."""


class SupplierDeleteBlockedError(SupplierServiceError):
    """Raised when deleting a supplier that is still referenced by related data."""

    def __init__(
        self,
        blockers: tuple[str, ...] = (),
        message: str = DELETE_BLOCKED_MESSAGE,
    ):
        super().__init__(message)
        self.blockers = blockers


class SupplierStaleError(SupplierServiceError):
    """Raised when a submitted form token no longer matches the target supplier."""


class SupplierDeleteStaleError(SupplierStaleError):
    """Raised when a delete confirmation token no longer matches the stored supplier."""


_in_audited_supplier_delete: ContextVar[bool] = ContextVar(
    "_in_audited_supplier_delete", default=False
)
_untracked_supplier_delete_lock = Lock()
_untracked_supplier_delete_generations: dict[str, int] = defaultdict(int)
_untracked_deleted_status_log_ids: dict[str, set[str]] = defaultdict(set)


def _record_untracked_supplier_delete(sender, instance: NhaCungCap, **kwargs) -> None:
    """Track in-process ORM deletes that bypass ``delete_supplier``."""
    if _in_audited_supplier_delete.get():
        return
    code = instance.pk
    queryset = NhatKyThaoTac.objects
    using = kwargs.get("using")
    if using:
        queryset = queryset.using(using)
    existing_status_ids = set(
        queryset.filter(
            loai_doi_tuong=AUDIT_OBJECT_SUPPLIER,
            ma_doi_tuong=code,
            hanh_dong__in=STATUS_AUDIT_ACTIONS,
        ).values_list("ma_nhat_ky", flat=True)
    )
    with _untracked_supplier_delete_lock:
        _untracked_supplier_delete_generations[code] += 1
        if existing_status_ids:
            _untracked_deleted_status_log_ids[code].update(existing_status_ids)


post_delete.connect(
    _record_untracked_supplier_delete,
    sender=NhaCungCap,
    dispatch_uid="inventory.record_untracked_supplier_delete",
)


def can_view_suppliers(user_roles: set[str]) -> bool:
    """Return True when ``user_roles`` grants read access to CN09 suppliers."""
    return bool(user_roles & SUPPLIER_VIEW_ROLES)


def can_manage_suppliers(user_roles: set[str]) -> bool:
    """Return True when ``user_roles`` grants write access to CN09 suppliers."""
    return bool(user_roles & SUPPLIER_MANAGE_ROLES)


def get_active_suppliers() -> QuerySet[NhaCungCap]:
    """Return suppliers with status ``DANG_HOP_TAC``, ordered by code ascending.

    CN10 integration note: discontinued suppliers (``NGUNG_HOP_TAC``) must not be
    selectable when creating new import receipts, and supplier status must still
    be re-checked via ``is_supplier_active`` (after locking/re-fetching) before
    confirming a receipt.
    """
    return NhaCungCap.objects.filter(
        trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC
    ).order_by("ma_nha_cung_cap")


def is_supplier_active(supplier: NhaCungCap) -> bool:
    """Return True when ``supplier`` is currently ``DANG_HOP_TAC``.

    CN10 integration note: discontinued suppliers must not be selectable for new
    import receipts and must be re-checked with this helper before confirming a
    receipt.
    """
    return supplier.trang_thai_hop_tac == TrangThaiHopTac.DANG_HOP_TAC


def is_supplier_discontinued(supplier: NhaCungCap) -> bool:
    """Return True when ``supplier`` has status ``NGUNG_HOP_TAC``."""
    return supplier.trang_thai_hop_tac == TrangThaiHopTac.NGUNG_HOP_TAC


def normalize_phone(value: str) -> str:
    """Strip surrounding whitespace and remove spaces, dots, and hyphens."""
    return PHONE_SEPARATOR_PATTERN.sub("", value.strip())


def is_valid_phone(normalized_phone: str) -> bool:
    """Return True when ``normalized_phone`` is a 10-digit Vietnamese number starting with 0."""
    return bool(PHONE_PATTERN.fullmatch(normalized_phone))


def normalize_optional_text(value: str | None) -> str | None:
    """Strip an optional text value, returning ``None`` instead of an empty string."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _validate_and_normalize_supplier_input(
    *,
    ten_nha_cung_cap: str,
    so_dien_thoai: str,
    dia_chi: str,
    email: str | None,
    ma_so_thue: str | None,
) -> tuple[str, str, str, str | None, str | None]:
    clean_name = ten_nha_cung_cap.strip()
    if not clean_name or len(clean_name) > MAX_NAME_LENGTH:
        raise ValueError("Tên nhà cung cấp không hợp lệ.")

    clean_phone = normalize_phone(so_dien_thoai)
    if not is_valid_phone(clean_phone):
        raise ValueError(INVALID_PHONE_MESSAGE)

    clean_address = dia_chi.strip()
    if not clean_address or len(clean_address) > MAX_ADDRESS_LENGTH:
        raise ValueError("Địa chỉ nhà cung cấp không hợp lệ.")

    clean_email = normalize_optional_text(email)
    if clean_email is not None:
        if len(clean_email) > MAX_EMAIL_LENGTH:
            raise ValueError(f"Email không được vượt quá {MAX_EMAIL_LENGTH} ký tự.")
        try:
            _EMAIL_VALIDATOR(clean_email)
        except DjangoValidationError as exc:
            raise ValueError(INVALID_EMAIL_MESSAGE) from exc

    clean_tax_code = normalize_optional_text(ma_so_thue)
    if clean_tax_code is not None and len(clean_tax_code) > MAX_TAX_CODE_LENGTH:
        raise ValueError(
            f"Mã số thuế không được vượt quá {MAX_TAX_CODE_LENGTH} ký tự."
        )

    return clean_name, clean_phone, clean_address, clean_email, clean_tax_code


def compute_supplier_identity_token(code: str) -> str:
    """Return a deletion-generation token identifying the current row for ``code``.

    Mirrors CN07/CN08: combines persisted ``XOA`` audit entries (shared across
    workers and restarts for deletions via ``delete_supplier``) with an
    in-process counter bumped on untracked ORM deletions. Editing or changing
    status on the same row preserves the token, while deleting and reusing
    ``code`` rotates it.
    """
    delete_logs = NhatKyThaoTac.objects.filter(
        loai_doi_tuong=AUDIT_OBJECT_SUPPLIER,
        ma_doi_tuong=code,
        hanh_dong=AUDIT_ACTION_DELETE,
    )
    delete_count = delete_logs.count()
    latest_delete_id = (
        delete_logs.order_by("-thoi_diem", "-ma_nhat_ky")
        .values_list("ma_nhat_ky", flat=True)
        .first()
        or ""
    )
    with _untracked_supplier_delete_lock:
        untracked_gen = _untracked_supplier_delete_generations.get(code, 0)
    payload = json.dumps(
        {
            "loai_doi_tuong": AUDIT_OBJECT_SUPPLIER,
            "code": code,
            "delete_count": delete_count,
            "latest_delete_id": latest_delete_id,
            "untracked_gen": untracked_gen,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_supplier_delete_token(supplier: NhaCungCap) -> str:
    """Return a deterministic fingerprint binding a delete confirmation to a row."""
    payload = json.dumps(
        {
            "identity": compute_supplier_identity_token(supplier.ma_nha_cung_cap),
            **build_supplier_snapshot(supplier),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _next_audit_timestamp(code: str):
    """Return a timestamp strictly after any existing audit entry for ``code``."""
    now = timezone.now()
    latest_time = (
        NhatKyThaoTac.objects.filter(
            loai_doi_tuong=AUDIT_OBJECT_SUPPLIER,
            ma_doi_tuong=code,
        )
        .order_by("-thoi_diem")
        .values_list("thoi_diem", flat=True)
        .first()
    )
    if latest_time is not None and latest_time >= now:
        return latest_time + timedelta(microseconds=1)
    return now


def is_tax_code_duplicate(
    tax_code: str | None, *, exclude_code: str | None = None
) -> bool:
    """Return True when another supplier has the exact same stripped tax code."""
    clean_tax_code = normalize_optional_text(tax_code)
    if clean_tax_code is None:
        return False
    queryset = NhaCungCap.objects.filter(ma_so_thue=clean_tax_code)
    if exclude_code is not None:
        queryset = queryset.exclude(pk=exclude_code)
    return queryset.exists()


def query_suppliers(*, keyword: str = "", status: str = ""):
    """Return suppliers matching ``keyword`` and ``status``, ordered by code ascending."""
    queryset = NhaCungCap.objects.order_by("ma_nha_cung_cap")
    if status in TrangThaiHopTac.values:
        queryset = queryset.filter(trang_thai_hop_tac=status)

    stripped_keyword = keyword.strip()
    if not stripped_keyword:
        return queryset

    needle = normalize_search_text(stripped_keyword)
    phone_needle = normalize_phone(stripped_keyword)
    if not needle and not phone_needle:
        return []

    matches: list[NhaCungCap] = []
    for supplier in queryset:
        if needle and (
            needle in normalize_search_text(supplier.ma_nha_cung_cap)
            or needle in normalize_search_text(supplier.ten_nha_cung_cap)
            or (
                supplier.ma_so_thue is not None
                and needle in normalize_search_text(supplier.ma_so_thue)
            )
        ):
            matches.append(supplier)
        elif phone_needle and phone_needle in supplier.so_dien_thoai:
            matches.append(supplier)
    return matches


def get_supplier(code: str) -> NhaCungCap | None:
    """Look up a supplier by primary key ``ma_nha_cung_cap``."""
    return NhaCungCap.objects.filter(pk=code).first()


def get_latest_status_log(code: str) -> NhatKyThaoTac | None:
    """Return the latest discontinue/re-activate audit entry for the current row of ``code``."""
    queryset = NhatKyThaoTac.objects.select_related("tai_khoan").filter(
        loai_doi_tuong=AUDIT_OBJECT_SUPPLIER,
        ma_doi_tuong=code,
        hanh_dong__in=STATUS_AUDIT_ACTIONS,
    )
    latest_delete_time = (
        NhatKyThaoTac.objects.filter(
            loai_doi_tuong=AUDIT_OBJECT_SUPPLIER,
            ma_doi_tuong=code,
            hanh_dong=AUDIT_ACTION_DELETE,
        )
        .order_by("-thoi_diem")
        .values_list("thoi_diem", flat=True)
        .first()
    )
    if latest_delete_time is not None:
        queryset = queryset.filter(thoi_diem__gt=latest_delete_time)
    with _untracked_supplier_delete_lock:
        excluded_ids = set(_untracked_deleted_status_log_ids.get(code, ()))
    if excluded_ids:
        queryset = queryset.exclude(ma_nhat_ky__in=excluded_ids)
    return queryset.order_by("-thoi_diem", "-ma_nhat_ky").first()


def generate_next_supplier_code() -> str:
    """Generate the next ``NCC`` code padded to the widest existing width (min 2).

    Only codes matching ``^NCC[0-9]+$`` advance the sequence and affect zero
    padding (e.g. empty → ``NCC01``, ``NCC99`` → ``NCC100``).
    """
    existing_codes = set(
        NhaCungCap.objects.filter(
            ma_nha_cung_cap__startswith=SUPPLIER_CODE_PREFIX
        ).values_list("ma_nha_cung_cap", flat=True)
    )
    max_number = 0
    width = SUPPLIER_CODE_MIN_WIDTH
    for code in existing_codes:
        match = SUPPLIER_CODE_PATTERN.fullmatch(code)
        if not match:
            continue
        digits = match.group(1)
        if len(digits) > width:
            width = len(digits)
        number = int(digits)
        if number > max_number:
            max_number = number

    next_number = max_number + 1
    candidate = f"{SUPPLIER_CODE_PREFIX}{next_number:0{width}d}"
    while candidate in existing_codes:
        next_number += 1
        candidate = f"{SUPPLIER_CODE_PREFIX}{next_number:0{width}d}"
    return candidate


def _is_code_collision(code: str, exc: IntegrityError) -> bool:
    detail = str(exc)
    table_pkey = f"{NhaCungCap._meta.db_table}_pkey"
    return (
        NhaCungCap.objects.filter(pk=code).exists()
        or "ma_nha_cung_cap" in detail
        or table_pkey in detail
    )


def _is_tax_code_constraint_violation(exc: IntegrityError) -> bool:
    detail = str(exc)
    return TAX_CODE_UNIQUE_CONSTRAINT_NAME in detail or "ma_so_thue" in detail


def get_supplier_reference_blockers(supplier: NhaCungCap) -> tuple[str, ...]:
    """Inspect ``NhaCungCap._meta.related_objects`` generically for linked records.

    Future referencing models (such as CN10 ``phieu_nhap.ma_nha_cung_cap``) are
    picked up automatically without modifying supplier logic.
    """
    blockers: list[str] = []
    direct_relations = []
    m2m_relations = []
    for relation in NhaCungCap._meta.related_objects:
        if relation.many_to_many:
            m2m_relations.append(relation)
        else:
            direct_relations.append(relation)

    checked_fk_models: set[type[models.Model]] = set()
    for relation in direct_relations:
        related_model = relation.related_model
        checked_fk_models.add(related_model)
        count = related_model._base_manager.filter(
            **{relation.field.name: supplier}
        ).count()
        if count > 0:
            label = str(
                related_model._meta.verbose_name_plural or related_model._meta.db_table
            )
            blockers.append(f"{count} {label}")

    for relation in m2m_relations:
        through = getattr(relation, "through", None)
        if through is not None and through in checked_fk_models:
            continue
        related_model = relation.related_model
        count = related_model._base_manager.filter(
            **{relation.field.name: supplier}
        ).count()
        if count > 0:
            label = str(
                related_model._meta.verbose_name_plural or related_model._meta.db_table
            )
            blockers.append(f"{count} {label}")

    return tuple(blockers)


def has_business_references(supplier: NhaCungCap) -> bool:
    """Return True when any related business record references ``supplier``."""
    return bool(get_supplier_reference_blockers(supplier))


def build_supplier_snapshot(supplier: NhaCungCap) -> dict[str, str | None]:
    """Return a JSON-serializable snapshot of a supplier for delete audit logs."""
    return {
        "ma_nha_cung_cap": supplier.ma_nha_cung_cap,
        "ten_nha_cung_cap": supplier.ten_nha_cung_cap,
        "so_dien_thoai": supplier.so_dien_thoai,
        "dia_chi": supplier.dia_chi,
        "email": supplier.email,
        "ma_so_thue": supplier.ma_so_thue,
        "trang_thai_hop_tac": supplier.trang_thai_hop_tac,
    }


def build_supplier_display(supplier: NhaCungCap) -> dict:
    """Build display-ready attributes for rendering a supplier in templates."""
    return {
        "code": supplier.ma_nha_cung_cap,
        "name": supplier.ten_nha_cung_cap,
        "phone": supplier.so_dien_thoai,
        "address": supplier.dia_chi,
        "email": supplier.email,
        "tax_code": supplier.ma_so_thue,
        "status": supplier.trang_thai_hop_tac,
        "status_label": supplier.get_trang_thai_hop_tac_display(),
        "is_discontinued": is_supplier_discontinued(supplier),
    }


def create_supplier(
    *,
    ten_nha_cung_cap: str,
    so_dien_thoai: str,
    dia_chi: str,
    email: str | None = None,
    ma_so_thue: str | None = None,
) -> NhaCungCap:
    """Create a new active supplier with an auto-generated code, retrying on collision."""
    clean_name, clean_phone, clean_address, clean_email, clean_tax_code = (
        _validate_and_normalize_supplier_input(
            ten_nha_cung_cap=ten_nha_cung_cap,
            so_dien_thoai=so_dien_thoai,
            dia_chi=dia_chi,
            email=email,
            ma_so_thue=ma_so_thue,
        )
    )

    for attempt in range(MAX_CODE_GENERATION_ATTEMPTS):
        code = generate_next_supplier_code()
        try:
            with transaction.atomic():
                if clean_tax_code is not None and is_tax_code_duplicate(clean_tax_code):
                    raise DuplicateTaxCodeError(DUPLICATE_TAX_CODE_MESSAGE)
                supplier = NhaCungCap(
                    ma_nha_cung_cap=code,
                    ten_nha_cung_cap=clean_name,
                    so_dien_thoai=clean_phone,
                    dia_chi=clean_address,
                    email=clean_email,
                    ma_so_thue=clean_tax_code,
                    trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC,
                )
                supplier.save(force_insert=True)
                return supplier
        except IntegrityError as exc:
            if clean_tax_code is not None and (
                is_tax_code_duplicate(clean_tax_code)
                or _is_tax_code_constraint_violation(exc)
            ):
                raise DuplicateTaxCodeError(DUPLICATE_TAX_CODE_MESSAGE) from exc
            if attempt + 1 < MAX_CODE_GENERATION_ATTEMPTS and _is_code_collision(
                code, exc
            ):
                continue
            raise

    raise IntegrityError("Không thể sinh mã nhà cung cấp duy nhất sau nhiều lần thử.")


def update_supplier(
    code: str,
    *,
    ten_nha_cung_cap: str,
    so_dien_thoai: str,
    dia_chi: str,
    email: str | None = None,
    ma_so_thue: str | None = None,
    expected_token: str,
) -> NhaCungCap:
    """Update editable fields of ``code`` atomically without altering code or status."""
    clean_name, clean_phone, clean_address, clean_email, clean_tax_code = (
        _validate_and_normalize_supplier_input(
            ten_nha_cung_cap=ten_nha_cung_cap,
            so_dien_thoai=so_dien_thoai,
            dia_chi=dia_chi,
            email=email,
            ma_so_thue=ma_so_thue,
        )
    )

    try:
        with transaction.atomic():
            current = NhaCungCap.objects.select_for_update().filter(pk=code).first()
            if current is None:
                raise NhaCungCap.DoesNotExist(f"{SUPPLIER_NOT_FOUND_MESSAGE}: {code}.")
            if not tokens_match(compute_supplier_identity_token(code), expected_token):
                raise SupplierStaleError(SUPPLIER_STALE_MESSAGE)
            if clean_tax_code != current.ma_so_thue and has_business_references(current):
                raise TaxCodeLockedError(
                    TAX_CODE_LOCKED_MESSAGE,
                    current_tax_code=current.ma_so_thue,
                )
            if clean_tax_code is not None and is_tax_code_duplicate(
                clean_tax_code, exclude_code=code
            ):
                raise DuplicateTaxCodeError(DUPLICATE_TAX_CODE_MESSAGE)

            current.ten_nha_cung_cap = clean_name
            current.so_dien_thoai = clean_phone
            current.dia_chi = clean_address
            current.email = clean_email
            current.ma_so_thue = clean_tax_code
            current.save(
                update_fields=[
                    "ten_nha_cung_cap",
                    "so_dien_thoai",
                    "dia_chi",
                    "email",
                    "ma_so_thue",
                ]
            )
            return current
    except IntegrityError as exc:
        if clean_tax_code is not None and (
            is_tax_code_duplicate(clean_tax_code, exclude_code=code)
            or _is_tax_code_constraint_violation(exc)
        ):
            raise DuplicateTaxCodeError(DUPLICATE_TAX_CODE_MESSAGE) from exc
        raise


def _change_supplier_status(
    code: str,
    *,
    expected_status: str,
    target_status: str,
    audit_action: str,
    already_message: str,
    reason: str,
    user,
    expected_token: str,
) -> NhaCungCap:
    """Atomically transition cooperation status and record one ``NhatKyThaoTac`` row."""
    clean_reason = reason.strip()
    if not clean_reason or len(clean_reason) > MAX_REASON_LENGTH:
        raise ValueError("Lý do thay đổi trạng thái hợp tác không hợp lệ.")

    with transaction.atomic():
        current = NhaCungCap.objects.select_for_update().filter(pk=code).first()
        if current is None:
            raise NhaCungCap.DoesNotExist(f"{SUPPLIER_NOT_FOUND_MESSAGE}: {code}.")
        if not tokens_match(compute_supplier_identity_token(code), expected_token):
            raise SupplierStaleError(SUPPLIER_STALE_MESSAGE)
        if current.trang_thai_hop_tac != expected_status:
            raise SupplierInvalidStatusTransitionError(already_message)

        updated_rows = NhaCungCap.objects.filter(
            pk=code,
            trang_thai_hop_tac=expected_status,
        ).update(trang_thai_hop_tac=target_status)
        if updated_rows != 1:
            raise SupplierInvalidStatusTransitionError(already_message)

        record_audit_log(
            loai_doi_tuong=AUDIT_OBJECT_SUPPLIER,
            ma_doi_tuong=code,
            hanh_dong=audit_action,
            ly_do=clean_reason,
            du_lieu_truoc={"trang_thai_hop_tac": expected_status},
            du_lieu_sau={"trang_thai_hop_tac": target_status},
            tai_khoan=user,
            thoi_diem=_next_audit_timestamp(code),
        )
        current.trang_thai_hop_tac = target_status
        return current


def discontinue_supplier(
    code: str,
    *,
    reason: str,
    user,
    expected_token: str,
) -> NhaCungCap:
    """Mark an active supplier as ``NGUNG_HOP_TAC`` and record the reason."""
    return _change_supplier_status(
        code,
        expected_status=TrangThaiHopTac.DANG_HOP_TAC,
        target_status=TrangThaiHopTac.NGUNG_HOP_TAC,
        audit_action=AUDIT_ACTION_DISCONTINUE,
        already_message=ALREADY_DISCONTINUED_MESSAGE,
        reason=reason,
        user=user,
        expected_token=expected_token,
    )


def reactivate_supplier(
    code: str,
    *,
    reason: str,
    user,
    expected_token: str,
) -> NhaCungCap:
    """Mark a discontinued supplier as ``DANG_HOP_TAC`` and record the reason."""
    return _change_supplier_status(
        code,
        expected_status=TrangThaiHopTac.NGUNG_HOP_TAC,
        target_status=TrangThaiHopTac.DANG_HOP_TAC,
        audit_action=AUDIT_ACTION_REACTIVATE,
        already_message=ALREADY_ACTIVE_MESSAGE,
        reason=reason,
        user=user,
        expected_token=expected_token,
    )


def delete_supplier(
    code: str,
    *,
    user,
    expected_token: str,
) -> None:
    """Delete an unreferenced supplier matching ``expected_token`` atomically."""
    with transaction.atomic():
        current = NhaCungCap.objects.select_for_update().filter(pk=code).first()
        if current is None:
            raise NhaCungCap.DoesNotExist(f"{SUPPLIER_NOT_FOUND_MESSAGE}: {code}.")
        if not tokens_match(compute_supplier_delete_token(current), expected_token):
            raise SupplierDeleteStaleError(SUPPLIER_DELETE_STALE_MESSAGE)

        blockers = get_supplier_reference_blockers(current)
        if blockers:
            raise SupplierDeleteBlockedError(blockers, DELETE_BLOCKED_MESSAGE)

        snapshot = build_supplier_snapshot(current)
        reset_token = _in_audited_supplier_delete.set(True)
        try:
            with transaction.atomic():
                current.delete()
        except (ProtectedError, IntegrityError) as exc:
            refreshed_blockers = get_supplier_reference_blockers(current)
            raise SupplierDeleteBlockedError(
                refreshed_blockers, DELETE_BLOCKED_MESSAGE
            ) from exc
        finally:
            _in_audited_supplier_delete.reset(reset_token)

        record_audit_log(
            loai_doi_tuong=AUDIT_OBJECT_SUPPLIER,
            ma_doi_tuong=code,
            hanh_dong=AUDIT_ACTION_DELETE,
            ly_do=None,
            du_lieu_truoc=snapshot,
            du_lieu_sau=None,
            tai_khoan=user,
            thoi_diem=_next_audit_timestamp(code),
        )


__all__ = [
    "ALREADY_ACTIVE_MESSAGE",
    "ALREADY_DISCONTINUED_MESSAGE",
    "AUDIT_ACTION_DELETE",
    "AUDIT_ACTION_DISCONTINUE",
    "AUDIT_ACTION_REACTIVATE",
    "AUDIT_OBJECT_SUPPLIER",
    "CREATE_SUCCESS_MESSAGE",
    "DELETE_BLOCKED_MESSAGE",
    "DELETE_SUCCESS_MESSAGE",
    "DISCONTINUE_SUCCESS_MESSAGE",
    "DUPLICATE_TAX_CODE_MESSAGE",
    "DuplicateTaxCodeError",
    "EMPTY_SUPPLIER_MESSAGE",
    "INVALID_EMAIL_MESSAGE",
    "INVALID_PHONE_MESSAGE",
    "MAX_ADDRESS_LENGTH",
    "MAX_EMAIL_LENGTH",
    "MAX_KEYWORD_LENGTH",
    "MAX_NAME_LENGTH",
    "MAX_REASON_LENGTH",
    "MAX_TAX_CODE_LENGTH",
    "NO_MATCH_SUPPLIER_MESSAGE",
    "REACTIVATE_SUCCESS_MESSAGE",
    "SAVE_ERROR_MESSAGE",
    "STATUS_AUDIT_ACTIONS",
    "STATUS_AUDIT_ACTION_LABELS",
    "SUPPLIER_ADDRESS_PREVIEW_LENGTH",
    "SUPPLIER_DELETE_STALE_MESSAGE",
    "SUPPLIER_LOAD_ERROR_MESSAGE",
    "SUPPLIER_MANAGE_ROLES",
    "SUPPLIER_NOT_FOUND_MESSAGE",
    "SUPPLIER_STALE_MESSAGE",
    "SUPPLIER_VIEW_ROLES",
    "SupplierDeleteBlockedError",
    "SupplierDeleteStaleError",
    "SupplierInvalidStatusTransitionError",
    "SupplierServiceError",
    "SupplierStaleError",
    "TAX_CODE_LOCKED_MESSAGE",
    "TAX_CODE_UNIQUE_CONSTRAINT_NAME",
    "TaxCodeLockedError",
    "UPDATE_SUCCESS_MESSAGE",
    "build_supplier_display",
    "build_supplier_snapshot",
    "can_manage_suppliers",
    "can_view_suppliers",
    "compute_supplier_delete_token",
    "compute_supplier_identity_token",
    "create_supplier",
    "delete_supplier",
    "discontinue_supplier",
    "format_audit_actor",
    "generate_next_supplier_code",
    "get_active_suppliers",
    "get_latest_status_log",
    "get_supplier",
    "get_supplier_reference_blockers",
    "has_business_references",
    "is_supplier_active",
    "is_supplier_discontinued",
    "is_tax_code_duplicate",
    "is_valid_phone",
    "normalize_optional_text",
    "normalize_phone",
    "query_suppliers",
    "reactivate_supplier",
    "tokens_match",
    "update_supplier",
]
