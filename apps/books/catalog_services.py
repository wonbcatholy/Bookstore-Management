"""Configuration, queries, permissions, and atomic mutations for CN08 book catalogs."""

from dataclasses import dataclass
import re
import unicodedata

from django.db import IntegrityError, models, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from apps.accounts.roles import ADMIN, INVENTORY
from apps.books.models import (
    NhaXuatBan,
    Sach,
    SachTacGia,
    SachTheLoai,
    TacGia,
    TheLoai,
    TrangThaiSuDung,
)
from apps.books.search import normalize_search_text
from apps.books.services import (
    AUDIT_ACTION_DELETE,
    MAX_CODE_GENERATION_ATTEMPTS,
    MAX_REASON_LENGTH,
    MAX_TITLE_LENGTH,
    SAVE_ERROR_MESSAGE,
)
from apps.common.models import NhatKyThaoTac, record_audit_log

CATALOG_VIEW_ROLES: frozenset[str] = frozenset({ADMIN, INVENTORY})
CATALOG_FULL_MANAGE_ROLES: frozenset[str] = frozenset({ADMIN, INVENTORY})
CATALOG_ADMIN_ONLY_ROLES: frozenset[str] = frozenset({ADMIN})

DEFAULT_CATALOG_GROUP = "the-loai"
MAX_CATALOG_NAME_LENGTH = MAX_TITLE_LENGTH
CATALOG_DESCRIPTION_PREVIEW_LENGTH = 80

AUDIT_ACTION_DISCONTINUE = "NGUNG_SU_DUNG"
AUDIT_ACTION_REACTIVATE = "SU_DUNG_LAI"
STATUS_AUDIT_ACTIONS: tuple[str, str] = (
    AUDIT_ACTION_DISCONTINUE,
    AUDIT_ACTION_REACTIVATE,
)

STATUS_AUDIT_ACTION_LABELS: dict[str, str] = {
    AUDIT_ACTION_DISCONTINUE: "Ngừng sử dụng",
    AUDIT_ACTION_REACTIVATE: "Sử dụng lại",
}

EMPTY_CATALOG_MESSAGE = "Chưa có dữ liệu"
NO_MATCH_CATALOG_MESSAGE = "Không tìm thấy kết quả phù hợp"
CATALOG_LOAD_ERROR_MESSAGE = "Không thể tải dữ liệu danh mục sách. Vui lòng thử lại."
CATALOG_NOT_FOUND_MESSAGE = "Không tìm thấy bản ghi"

_BOOK_THROUGH_MODELS: frozenset[type[models.Model]] = frozenset(
    {SachTacGia, SachTheLoai}
)


@dataclass(frozen=True)
class CatalogSpec:
    """Declarative metadata describing one managed book catalog table."""

    slug: str
    model: type[models.Model]
    pk_field: str
    name_field: str
    code_prefix: str
    code_min_width: int
    unique_name: bool
    unique_constraint_name: str | None
    audit_object: str
    label: str
    label_lower: str
    code_label: str
    name_label: str
    manage_roles: frozenset[str]

    @property
    def code_pattern(self) -> re.Pattern[str]:
        return re.compile(rf"^{re.escape(self.code_prefix)}([0-9]+)$")

    @property
    def duplicate_name_message(self) -> str:
        return f"Tên {self.label_lower} đã tồn tại."

    @property
    def create_success_message(self) -> str:
        return f"Thêm {self.label_lower} thành công"

    @property
    def update_success_message(self) -> str:
        return f"Cập nhật {self.label_lower} thành công"

    @property
    def discontinue_success_message(self) -> str:
        return f"Ngừng sử dụng {self.label_lower} thành công"

    @property
    def reactivate_success_message(self) -> str:
        return f"Sử dụng lại {self.label_lower} thành công"

    @property
    def already_discontinued_message(self) -> str:
        return f"{self.label} đã ngừng sử dụng"

    @property
    def already_active_message(self) -> str:
        return f"{self.label} đang được sử dụng"

    @property
    def delete_success_message(self) -> str:
        return f"Xóa {self.label_lower} thành công"


CATALOG_SPECS: tuple[CatalogSpec, ...] = (
    CatalogSpec(
        slug="the-loai",
        model=TheLoai,
        pk_field="ma_the_loai",
        name_field="ten_the_loai",
        code_prefix="TL",
        code_min_width=2,
        unique_name=True,
        unique_constraint_name="unique_ten_the_loai",
        audit_object="TheLoai",
        label="Thể loại",
        label_lower="thể loại",
        code_label="Mã thể loại",
        name_label="Tên thể loại",
        manage_roles=CATALOG_FULL_MANAGE_ROLES,
    ),
    CatalogSpec(
        slug="tac-gia",
        model=TacGia,
        pk_field="ma_tac_gia",
        name_field="ten_tac_gia",
        code_prefix="TG",
        code_min_width=3,
        unique_name=False,
        unique_constraint_name=None,
        audit_object="TacGia",
        label="Tác giả",
        label_lower="tác giả",
        code_label="Mã tác giả",
        name_label="Tên tác giả",
        manage_roles=CATALOG_FULL_MANAGE_ROLES,
    ),
    CatalogSpec(
        slug="nha-xuat-ban",
        model=NhaXuatBan,
        pk_field="ma_nha_xuat_ban",
        name_field="ten_nha_xuat_ban",
        code_prefix="NXB",
        code_min_width=2,
        unique_name=True,
        unique_constraint_name="unique_ten_nha_xuat_ban",
        audit_object="NhaXuatBan",
        label="Nhà xuất bản",
        label_lower="nhà xuất bản",
        code_label="Mã nhà xuất bản",
        name_label="Tên nhà xuất bản",
        manage_roles=CATALOG_ADMIN_ONLY_ROLES,
    ),
)

CATALOG_SPECS_BY_SLUG: dict[str, CatalogSpec] = {
    spec.slug: spec for spec in CATALOG_SPECS
}


@dataclass(frozen=True)
class CatalogDeleteBlockers:
    """Summary of related objects preventing deletion of a catalog record."""

    book_count: int = 0
    other_blockers: tuple[str, ...] = ()

    @property
    def is_blocked(self) -> bool:
        return self.book_count > 0 or bool(self.other_blockers)

    def format_message(self, spec: CatalogSpec) -> str:
        parts: list[str] = []
        if self.book_count > 0:
            parts.append(f"{self.book_count} sách liên kết")
        parts.extend(self.other_blockers)
        if parts:
            detail = "; ".join(parts)
            return f"Không thể xóa: {spec.label_lower} đang được sử dụng ({detail})."
        return (
            f"Không thể xóa: {spec.label_lower} đang được sử dụng bởi dữ liệu liên quan."
        )


class CatalogServiceError(Exception):
    """Base domain exception for catalog management operations."""


class DuplicateCatalogNameError(CatalogServiceError):
    """Raised when a category or publisher name collides after strip + lower."""


class CatalogInvalidStatusTransitionError(CatalogServiceError):
    """Raised when discontinuing an inactive item or reactivating an active item."""


class CatalogDeleteBlockedError(CatalogServiceError):
    """Raised when deleting a catalog record that is still referenced."""

    def __init__(self, blockers: CatalogDeleteBlockers, message: str):
        super().__init__(message)
        self.blockers = blockers


def get_catalog_spec(group: str) -> CatalogSpec | None:
    """Return the ``CatalogSpec`` matching URL slug ``group``, or None."""
    return CATALOG_SPECS_BY_SLUG.get(group)


def can_view_catalog(user_roles: set[str]) -> bool:
    """Return True when ``user_roles`` grants read access to CN08 book catalogs."""
    return bool(user_roles & CATALOG_VIEW_ROLES)


def can_manage_catalog(user_roles: set[str], spec: CatalogSpec) -> bool:
    """Return True when ``user_roles`` grants write actions for ``spec``."""
    return bool(user_roles & spec.manage_roles)


def get_item_code(spec: CatalogSpec, item: models.Model) -> str:
    """Read the primary-key code string from a catalog instance."""
    return getattr(item, spec.pk_field)


def get_item_name(spec: CatalogSpec, item: models.Model) -> str:
    """Read the display name string from a catalog instance."""
    return getattr(item, spec.name_field)


def is_item_discontinued(item: models.Model) -> bool:
    """Return True when a catalog record is marked ``NGUNG_SU_DUNG``."""
    return item.trang_thai_su_dung == TrangThaiSuDung.NGUNG_SU_DUNG


def normalize_catalog_name(value: str) -> str:
    """Normalize a catalog name with NFC, strip, and ``str.lower()`` keeping diacritics."""
    return unicodedata.normalize("NFC", value).strip().lower()


def is_catalog_name_duplicate(
    spec: CatalogSpec,
    name: str,
    *,
    exclude_code: str | None = None,
) -> bool:
    """Return True when another row in ``spec`` shares the same normalized name."""
    if not spec.unique_name:
        return False
    target = normalize_catalog_name(name)
    if not target:
        return False
    queryset = spec.model.objects.all()
    if exclude_code is not None:
        queryset = queryset.exclude(pk=exclude_code)
    return any(
        normalize_catalog_name(existing_name) == target
        for existing_name in queryset.values_list(spec.name_field, flat=True).iterator()
    )


def query_catalog_items(
    spec: CatalogSpec,
    *,
    keyword: str = "",
    status: str = "",
):
    """Return catalog rows matching ``keyword`` and ``status``, ordered by code asc."""
    queryset = spec.model.objects.order_by(spec.pk_field)
    if status in TrangThaiSuDung.values:
        queryset = queryset.filter(trang_thai_su_dung=status)

    stripped_keyword = keyword.strip()
    if not stripped_keyword:
        return queryset

    needle = normalize_search_text(stripped_keyword)
    if not needle:
        return []

    return [
        item
        for item in queryset
        if needle in normalize_search_text(get_item_code(spec, item))
        or needle in normalize_search_text(get_item_name(spec, item))
    ]


def get_catalog_item(spec: CatalogSpec, code: str) -> models.Model | None:
    """Look up a single catalog item by primary key code."""
    return spec.model.objects.filter(pk=code).first()


def get_linked_book_count(spec: CatalogSpec, item: models.Model) -> int:
    """Return the count of books referencing ``item``."""
    if spec.model is TheLoai:
        return SachTheLoai._base_manager.filter(the_loai_id=item.pk).count()
    if spec.model is TacGia:
        return SachTacGia._base_manager.filter(tac_gia_id=item.pk).count()
    return Sach._base_manager.filter(nha_xuat_ban_id=item.pk).count()


def get_latest_status_log(spec: CatalogSpec, code: str) -> NhatKyThaoTac | None:
    """Return the newest discontinue or re-activate audit log entry for ``code``."""
    return (
        NhatKyThaoTac.objects.select_related("tai_khoan")
        .filter(
            loai_doi_tuong=spec.audit_object,
            ma_doi_tuong=code,
            hanh_dong__in=STATUS_AUDIT_ACTIONS,
        )
        .order_by("-thoi_diem", "-ma_nhat_ky")
        .first()
    )


def format_audit_actor(user) -> str:
    """Format the audit entry actor name including username when a full name exists."""
    username = user.get_username()
    full_name = user.get_full_name().strip()
    if full_name and full_name != username:
        return f"{full_name} ({username})"
    return username


def generate_next_catalog_code(spec: CatalogSpec) -> str:
    """Generate the next sequential code padded to the widest existing prefix width.

    Only existing codes matching ``^<PREFIX>[0-9]+$`` advance the sequence and
    influence padding width (floored at ``spec.code_min_width``).
    """
    existing_codes = set(
        spec.model.objects.filter(
            **{f"{spec.pk_field}__startswith": spec.code_prefix}
        ).values_list(spec.pk_field, flat=True)
    )
    pattern = spec.code_pattern
    max_number = 0
    width = spec.code_min_width
    for code in existing_codes:
        match = pattern.fullmatch(code)
        if not match:
            continue
        digits = match.group(1)
        if len(digits) > width:
            width = len(digits)
        number = int(digits)
        if number > max_number:
            max_number = number

    next_number = max_number + 1
    candidate = f"{spec.code_prefix}{next_number:0{width}d}"
    while candidate in existing_codes:
        next_number += 1
        candidate = f"{spec.code_prefix}{next_number:0{width}d}"
    return candidate


def _is_code_collision(spec: CatalogSpec, code: str, exc: IntegrityError) -> bool:
    detail = str(exc)
    table_pkey = f"{spec.model._meta.db_table}_pkey"
    return (
        spec.model.objects.filter(pk=code).exists()
        or spec.pk_field in detail
        or table_pkey in detail
    )


def _is_name_constraint_violation(spec: CatalogSpec, exc: IntegrityError) -> bool:
    if not spec.unique_name:
        return False
    detail = str(exc)
    return (
        bool(spec.unique_constraint_name and spec.unique_constraint_name in detail)
        or spec.name_field in detail
    )


def create_catalog_item(spec: CatalogSpec, *, ten: str, mo_ta: str) -> models.Model:
    """Create a new active catalog record with auto-generated code and retry on race."""
    clean_name = ten.strip()
    clean_desc = mo_ta.strip()
    if not clean_name or len(clean_name) > MAX_CATALOG_NAME_LENGTH:
        raise ValueError(f"Tên {spec.label_lower} không hợp lệ.")

    for attempt in range(MAX_CODE_GENERATION_ATTEMPTS):
        code = generate_next_catalog_code(spec)
        try:
            with transaction.atomic():
                if spec.unique_name and is_catalog_name_duplicate(spec, clean_name):
                    raise DuplicateCatalogNameError(spec.duplicate_name_message)
                item = spec.model(
                    **{
                        spec.pk_field: code,
                        spec.name_field: clean_name,
                        "mo_ta": clean_desc,
                        "trang_thai_su_dung": TrangThaiSuDung.DANG_SU_DUNG,
                    }
                )
                item.save(force_insert=True)
                return item
        except IntegrityError as exc:
            if spec.unique_name and (
                is_catalog_name_duplicate(spec, clean_name)
                or _is_name_constraint_violation(spec, exc)
            ):
                raise DuplicateCatalogNameError(spec.duplicate_name_message) from exc
            if attempt + 1 < MAX_CODE_GENERATION_ATTEMPTS and _is_code_collision(
                spec, code, exc
            ):
                continue
            raise

    raise IntegrityError(
        f"Không thể sinh {spec.code_label.lower()} duy nhất sau nhiều lần thử."
    )


def update_catalog_item(
    spec: CatalogSpec,
    code: str,
    *,
    ten: str,
    mo_ta: str,
) -> models.Model:
    """Update only name and description of a catalog record atomically."""
    clean_name = ten.strip()
    clean_desc = mo_ta.strip()
    if not clean_name or len(clean_name) > MAX_CATALOG_NAME_LENGTH:
        raise ValueError(f"Tên {spec.label_lower} không hợp lệ.")

    try:
        with transaction.atomic():
            current_item = (
                spec.model.objects.select_for_update().filter(pk=code).first()
            )
            if current_item is None:
                raise spec.model.DoesNotExist(f"{CATALOG_NOT_FOUND_MESSAGE}: {code}.")
            if spec.unique_name and is_catalog_name_duplicate(
                spec, clean_name, exclude_code=code
            ):
                raise DuplicateCatalogNameError(spec.duplicate_name_message)
            setattr(current_item, spec.name_field, clean_name)
            current_item.mo_ta = clean_desc
            current_item.save(update_fields=[spec.name_field, "mo_ta"])
            return current_item
    except IntegrityError as exc:
        if spec.unique_name and (
            is_catalog_name_duplicate(spec, clean_name, exclude_code=code)
            or _is_name_constraint_violation(spec, exc)
        ):
            raise DuplicateCatalogNameError(spec.duplicate_name_message) from exc
        raise


def _change_catalog_status(
    spec: CatalogSpec,
    code: str,
    *,
    expected_status: str,
    target_status: str,
    audit_action: str,
    already_message: str,
    reason: str,
    user,
) -> models.Model:
    """Atomically transition usage status and record a single ``NhatKyThaoTac`` entry."""
    clean_reason = reason.strip()
    if not clean_reason or len(clean_reason) > MAX_REASON_LENGTH:
        raise ValueError("Lý do thay đổi trạng thái không hợp lệ.")

    with transaction.atomic():
        current_item = spec.model.objects.select_for_update().filter(pk=code).first()
        if current_item is None:
            raise spec.model.DoesNotExist(f"{CATALOG_NOT_FOUND_MESSAGE}: {code}.")
        if current_item.trang_thai_su_dung != expected_status:
            raise CatalogInvalidStatusTransitionError(already_message)

        updated_rows = spec.model.objects.filter(
            pk=code,
            trang_thai_su_dung=expected_status,
        ).update(trang_thai_su_dung=target_status)
        if updated_rows != 1:
            raise CatalogInvalidStatusTransitionError(already_message)

        record_audit_log(
            loai_doi_tuong=spec.audit_object,
            ma_doi_tuong=code,
            hanh_dong=audit_action,
            ly_do=clean_reason,
            du_lieu_truoc={"trang_thai_su_dung": expected_status},
            du_lieu_sau={"trang_thai_su_dung": target_status},
            tai_khoan=user,
            thoi_diem=timezone.now(),
        )
        current_item.trang_thai_su_dung = target_status
        return current_item


def discontinue_catalog_item(
    spec: CatalogSpec,
    code: str,
    *,
    reason: str,
    user,
) -> models.Model:
    """Mark an active catalog item as ``NGUNG_SU_DUNG`` and log the reason."""
    return _change_catalog_status(
        spec,
        code,
        expected_status=TrangThaiSuDung.DANG_SU_DUNG,
        target_status=TrangThaiSuDung.NGUNG_SU_DUNG,
        audit_action=AUDIT_ACTION_DISCONTINUE,
        already_message=spec.already_discontinued_message,
        reason=reason,
        user=user,
    )


def reactivate_catalog_item(
    spec: CatalogSpec,
    code: str,
    *,
    reason: str,
    user,
) -> models.Model:
    """Mark a discontinued catalog item as ``DANG_SU_DUNG`` and log the reason."""
    return _change_catalog_status(
        spec,
        code,
        expected_status=TrangThaiSuDung.NGUNG_SU_DUNG,
        target_status=TrangThaiSuDung.DANG_SU_DUNG,
        audit_action=AUDIT_ACTION_REACTIVATE,
        already_message=spec.already_active_message,
        reason=reason,
        user=user,
    )


def get_catalog_delete_blockers(
    spec: CatalogSpec, item: models.Model
) -> CatalogDeleteBlockers:
    """Inspect ``_meta.related_objects`` generically for any record referencing ``item``."""
    book_count = 0
    other_blockers: list[str] = []
    direct_relations = []
    m2m_relations = []
    for relation in spec.model._meta.related_objects:
        if relation.many_to_many:
            m2m_relations.append(relation)
        else:
            direct_relations.append(relation)

    checked_fk_models: set[type[models.Model]] = set()
    for relation in direct_relations:
        related_model = relation.related_model
        checked_fk_models.add(related_model)
        count = related_model._base_manager.filter(**{relation.field.name: item}).count()
        if count == 0:
            continue
        if related_model is Sach or related_model in _BOOK_THROUGH_MODELS:
            book_count += count
        else:
            label = str(
                related_model._meta.verbose_name_plural
                or related_model._meta.db_table
            )
            other_blockers.append(f"{count} {label}")

    for relation in m2m_relations:
        through = getattr(relation, "through", None)
        if through is not None and through in checked_fk_models:
            continue
        related_model = relation.related_model
        count = related_model._base_manager.filter(**{relation.field.name: item}).count()
        if count == 0:
            continue
        if related_model is Sach:
            book_count += count
        else:
            label = str(
                related_model._meta.verbose_name_plural
                or related_model._meta.db_table
            )
            other_blockers.append(f"{count} {label}")

    return CatalogDeleteBlockers(
        book_count=book_count,
        other_blockers=tuple(other_blockers),
    )


def build_catalog_snapshot(spec: CatalogSpec, item: models.Model) -> dict[str, str]:
    """Return a JSON-serializable snapshot of a catalog record for delete audit logs."""
    return {
        spec.pk_field: get_item_code(spec, item),
        spec.name_field: get_item_name(spec, item),
        "mo_ta": item.mo_ta or "",
        "trang_thai_su_dung": item.trang_thai_su_dung,
    }


def delete_catalog_item(spec: CatalogSpec, code: str, *, user) -> None:
    """Delete an unreferenced catalog item and persist a ``XOA`` audit entry atomically."""
    with transaction.atomic():
        current_item = spec.model.objects.select_for_update().filter(pk=code).first()
        if current_item is None:
            raise spec.model.DoesNotExist(f"{CATALOG_NOT_FOUND_MESSAGE}: {code}.")

        blockers = get_catalog_delete_blockers(spec, current_item)
        if blockers.is_blocked:
            raise CatalogDeleteBlockedError(blockers, blockers.format_message(spec))

        snapshot = build_catalog_snapshot(spec, current_item)
        try:
            with transaction.atomic():
                current_item.delete()
        except (ProtectedError, IntegrityError) as exc:
            refreshed_blockers = get_catalog_delete_blockers(spec, current_item)
            raise CatalogDeleteBlockedError(
                refreshed_blockers, refreshed_blockers.format_message(spec)
            ) from exc

        record_audit_log(
            loai_doi_tuong=spec.audit_object,
            ma_doi_tuong=code,
            hanh_dong=AUDIT_ACTION_DELETE,
            ly_do=None,
            du_lieu_truoc=snapshot,
            du_lieu_sau=None,
            tai_khoan=user,
            thoi_diem=timezone.now(),
        )


def build_catalog_display(spec: CatalogSpec, item: models.Model) -> dict:
    """Build display-ready attributes for a catalog record."""
    return {
        "code": get_item_code(spec, item),
        "name": get_item_name(spec, item),
        "description": item.mo_ta or "",
        "status": item.trang_thai_su_dung,
        "status_label": item.get_trang_thai_su_dung_display(),
        "is_discontinued": is_item_discontinued(item),
    }


__all__ = [
    "AUDIT_ACTION_DELETE",
    "AUDIT_ACTION_DISCONTINUE",
    "AUDIT_ACTION_REACTIVATE",
    "CATALOG_LOAD_ERROR_MESSAGE",
    "CATALOG_NOT_FOUND_MESSAGE",
    "CATALOG_SPECS",
    "CATALOG_SPECS_BY_SLUG",
    "CATALOG_VIEW_ROLES",
    "CatalogDeleteBlockedError",
    "CatalogDeleteBlockers",
    "CatalogInvalidStatusTransitionError",
    "CatalogServiceError",
    "CatalogSpec",
    "DEFAULT_CATALOG_GROUP",
    "DuplicateCatalogNameError",
    "EMPTY_CATALOG_MESSAGE",
    "MAX_CATALOG_NAME_LENGTH",
    "MAX_REASON_LENGTH",
    "NO_MATCH_CATALOG_MESSAGE",
    "SAVE_ERROR_MESSAGE",
    "STATUS_AUDIT_ACTIONS",
    "STATUS_AUDIT_ACTION_LABELS",
    "build_catalog_display",
    "build_catalog_snapshot",
    "can_manage_catalog",
    "can_view_catalog",
    "create_catalog_item",
    "delete_catalog_item",
    "discontinue_catalog_item",
    "format_audit_actor",
    "generate_next_catalog_code",
    "get_catalog_delete_blockers",
    "get_catalog_item",
    "get_catalog_spec",
    "get_item_code",
    "get_item_name",
    "get_latest_status_log",
    "get_linked_book_count",
    "is_catalog_name_duplicate",
    "is_item_discontinued",
    "normalize_catalog_name",
    "query_catalog_items",
    "reactivate_catalog_item",
    "update_catalog_item",
]
