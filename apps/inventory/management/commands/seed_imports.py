"""Idempotent management command to seed 20 deterministic demo import receipts (CN10).

Requires books (``seed_data``), demo users ``inventory_demo`` and ``admin_demo``
(``seed_demo_users``), and at least one active supplier (``seed_suppliers``).
Raises ``CommandError`` without modifying the database if any prerequisite is missing.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone as dt_timezone
import json
import random

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.books.models import Sach, TrangThaiKinhDoanh
from apps.books.seed_catalog import SEED_BOOKS, compute_isbn13
from apps.books.services import normalize_isbn
from apps.common.models import NhatKyThaoTac, _serialize_audit_payload
from apps.inventory.import_services import (
    AUDIT_ACTION_CANCEL,
    AUDIT_ACTION_CONFIRM,
    AUDIT_ACTION_CREATE,
    AUDIT_OBJECT_IMPORT,
    ImportLineInput,
    cancel_import_receipt,
    compute_receipt_confirm_token,
    confirm_import_receipt,
    create_import_receipt,
)
from apps.inventory.management.commands.seed_suppliers import NHA_CUNG_CAP_MAU
from apps.inventory.models import NhaCungCap, PhieuNhap, TrangThaiPhieuNhap
from apps.inventory.supplier_services import get_active_suppliers

DEMO_NOTE_PREFIX = "[Dữ liệu mẫu]"
DEMO_KEY_PREFIX = "#CN10-"
RANDOM_SEED = 20261210
REQUIRED_USERNAMES: tuple[str, str] = ("inventory_demo", "admin_demo")
LEGACY_DEMO_BOOK_ISBNS: dict[str, str] = {
    "S01": "9780306406157",
    "S02": "9780132350884",
}


@dataclass(frozen=True)
class DemoReceiptSpec:
    key: str
    status: str
    days_ago: int
    hour: int
    minute: int
    line_count: int
    note: str
    has_supplier: bool = True
    action_offset_minutes: int = 0
    cancel_reason: str = ""
    include_discontinued: bool = False


DEMO_RECEIPT_SPECS: tuple[DemoReceiptSpec, ...] = (
    DemoReceiptSpec("CN10-01", TrangThaiPhieuNhap.DA_XAC_NHAN, 88, 9, 15, 4, "Nhập bổ sung đầu quý cho kệ văn học và kỹ năng", action_offset_minutes=35),
    DemoReceiptSpec("CN10-02", TrangThaiPhieuNhap.DA_XAC_NHAN, 83, 14, 20, 3, "Nhập lô sách bán chạy tháng trước", action_offset_minutes=50),
    DemoReceiptSpec("CN10-03", TrangThaiPhieuNhap.DA_XAC_NHAN, 78, 10, 5, 6, "Nhập tổng hợp nhiều đầu sách mới phát hành", action_offset_minutes=25),
    DemoReceiptSpec("CN10-04", TrangThaiPhieuNhap.DA_HUY, 73, 16, 10, 2, "Đề xuất nhập bổ sung đầu tuần", action_offset_minutes=45, cancel_reason="Nhà cung cấp báo tạm hết hàng, chuyển sang đợt nhập sau."),
    DemoReceiptSpec("CN10-05", TrangThaiPhieuNhap.DA_XAC_NHAN, 68, 8, 45, 2, "Nhập thêm bản lưu kho theo đơn đặt trước (có đầu sách ngừng kinh doanh)", action_offset_minutes=40, include_discontinued=True),
    DemoReceiptSpec("CN10-06", TrangThaiPhieuNhap.DA_XAC_NHAN, 62, 11, 30, 5, "Nhập định kỳ giữa tháng", action_offset_minutes=30),
    DemoReceiptSpec("CN10-07", TrangThaiPhieuNhap.DA_XAC_NHAN, 57, 15, 0, 1, "Nhập gấp một đầu sách sắp hết tồn", action_offset_minutes=65),
    DemoReceiptSpec("CN10-08", TrangThaiPhieuNhap.DA_XAC_NHAN, 51, 9, 40, 4, "Nhập lô sách thiếu nhi cuối tuần", action_offset_minutes=20),
    DemoReceiptSpec("CN10-09", TrangThaiPhieuNhap.DA_XAC_NHAN, 46, 13, 50, 3, "Nhập tái bản đợt mới từ nhà cung cấp", action_offset_minutes=55),
    DemoReceiptSpec("CN10-10", TrangThaiPhieuNhap.DA_XAC_NHAN, 40, 10, 25, 5, "Nhập hàng chuẩn bị chương trình khuyến mãi", action_offset_minutes=35),
    DemoReceiptSpec("CN10-11", TrangThaiPhieuNhap.DA_HUY, 34, 17, 5, 3, "Phiếu nhập dự kiến cuối tháng", action_offset_minutes=80, cancel_reason="Lập nhầm nhà cung cấp và áp dụng đơn giá báo giá cũ."),
    DemoReceiptSpec("CN10-12", TrangThaiPhieuNhap.DA_XAC_NHAN, 29, 8, 30, 6, "Nhập bổ sung kho chính đầu tháng", action_offset_minutes=45),
    DemoReceiptSpec("CN10-13", TrangThaiPhieuNhap.DA_XAC_NHAN, 23, 14, 15, 2, "Nhập thêm sách kinh tế – quản trị", action_offset_minutes=30),
    DemoReceiptSpec("CN10-14", TrangThaiPhieuNhap.DA_XAC_NHAN, 18, 9, 55, 4, "Nhập bổ sung sách khoa học và tham khảo", action_offset_minutes=50),
    DemoReceiptSpec("CN10-15", TrangThaiPhieuNhap.DA_XAC_NHAN, 12, 15, 40, 3, "Nhập lô sách ngoại văn và dịch thuật", action_offset_minutes=25),
    DemoReceiptSpec("CN10-16", TrangThaiPhieuNhap.DA_XAC_NHAN, 7, 10, 10, 5, "Nhập định kỳ tuần trước", action_offset_minutes=40),
    DemoReceiptSpec("CN10-17", TrangThaiPhieuNhap.NHAP, 5, 16, 20, 3, "Nháp chờ đối chiếu hóa đơn giao hàng"),
    DemoReceiptSpec("CN10-18", TrangThaiPhieuNhap.NHAP, 3, 11, 0, 2, "Nháp chưa chốt nhà cung cấp", has_supplier=False),
    DemoReceiptSpec("CN10-19", TrangThaiPhieuNhap.NHAP, 2, 14, 35, 0, "Nháp mới tạo, chưa thêm dòng sách"),
    DemoReceiptSpec("CN10-20", TrangThaiPhieuNhap.NHAP, 1, 9, 10, 4, "Nháp chuẩn bị nhập đợt tới"),
)


def _compute_import_price(retail_price: int, rng: random.Random) -> int:
    ratio = rng.uniform(0.60, 0.75)
    raw_price = retail_price * ratio
    if retail_price >= 2000:
        return int(round(raw_price / 1000.0)) * 1000
    return int(round(raw_price))


def _build_local_timestamp(anchor_date, days_ago: int, hour: int, minute: int) -> datetime:
    naive = datetime.combine(anchor_date - timedelta(days=days_ago), time(hour, minute))
    if settings.USE_TZ:
        aware = timezone.make_aware(naive, timezone.get_current_timezone())
        return aware.astimezone(dt_timezone.utc)
    return naive


def _get_demo_books() -> list[Sach]:
    """Return only books seeded by ``seed_data``, matched by code and normalized ISBN."""
    expected_isbn_by_code = dict(LEGACY_DEMO_BOOK_ISBNS)
    for index in range(1, len(SEED_BOOKS) + 1):
        expected_isbn_by_code[f"S{index:06d}"] = compute_isbn13(index)
    candidates = Sach.objects.filter(ma_sach__in=expected_isbn_by_code).order_by(
        "ma_sach"
    )
    return [
        book
        for book in candidates
        if normalize_isbn(book.isbn) == expected_isbn_by_code[book.ma_sach]
    ]


def _get_active_demo_suppliers() -> list[NhaCungCap]:
    """Return only active suppliers from ``seed_suppliers``, matched by code and tax code."""
    expected_code_by_tax = {ma_so_thue: ma for ma, *_rest, ma_so_thue in NHA_CUNG_CAP_MAU}
    candidates = get_active_suppliers().filter(ma_so_thue__in=expected_code_by_tax)
    return [
        supplier
        for supplier in candidates
        if expected_code_by_tax.get(supplier.ma_so_thue) == supplier.ma_nha_cung_cap
    ]


def _patch_snapshot_timestamps(
    raw_payload: str | None,
    updates: dict[str, str],
) -> str | None:
    if raw_payload is None:
        return None
    data = json.loads(raw_payload)
    for key, value in updates.items():
        if key in data:
            data[key] = value
    return _serialize_audit_payload(data)


def _backdate_audit_entry(
    receipt_code: str,
    action: str,
    *,
    timestamp: datetime,
    before_updates: dict[str, str] | None = None,
    after_updates: dict[str, str] | None = None,
) -> None:
    entry = NhatKyThaoTac.objects.get(
        loai_doi_tuong=AUDIT_OBJECT_IMPORT,
        ma_doi_tuong=receipt_code,
        hanh_dong=action,
    )
    update_kwargs = {"thoi_diem": timestamp}
    if before_updates:
        update_kwargs["du_lieu_truoc"] = _patch_snapshot_timestamps(
            entry.du_lieu_truoc, before_updates
        )
    if after_updates:
        update_kwargs["du_lieu_sau"] = _patch_snapshot_timestamps(
            entry.du_lieu_sau, after_updates
        )
    NhatKyThaoTac.objects.filter(pk=entry.pk).update(**update_kwargs)


def _select_lines(
    spec: DemoReceiptSpec,
    books: list[Sach],
    discontinued_books: list[Sach],
    rng: random.Random,
) -> list[ImportLineInput]:
    count = min(spec.line_count, len(books))
    if count <= 0:
        return []
    if spec.include_discontinued and discontinued_books:
        featured = discontinued_books[0]
        remaining_pool = [book for book in books if book.ma_sach != featured.ma_sach]
        chosen = [featured] + rng.sample(remaining_pool, count - 1)
    else:
        chosen = rng.sample(books, count)
    return [
        ImportLineInput(
            ma_sach=book.ma_sach,
            so_luong=rng.randint(5, 100),
            don_gia_nhap=_compute_import_price(book.gia_ban_hien_hanh, rng),
        )
        for book in chosen
    ]


class Command(BaseCommand):
    help = (
        "Khởi tạo 20 phiếu nhập sách mẫu cố định và an toàn khi chạy lại (CN10). "
        "Yêu cầu đã chạy seed_data, seed_demo_users và seed_suppliers."
    )

    @transaction.atomic
    def handle(self, *args, **options):
        existing_count = PhieuNhap.objects.filter(
            ghi_chu__startswith=DEMO_NOTE_PREFIX,
            ghi_chu__contains=DEMO_KEY_PREFIX,
        ).count()
        if existing_count > 0:
            self.stdout.write(
                f"Dữ liệu phiếu nhập mẫu đã tồn tại ({existing_count} phiếu). "
                "Bỏ qua, không tạo thêm và không thay đổi tồn kho."
            )
            return

        User = get_user_model()
        users_by_name = {
            user.username: user
            for user in User.objects.filter(username__in=REQUIRED_USERNAMES)
        }
        missing_users = [name for name in REQUIRED_USERNAMES if name not in users_by_name]
        if missing_users:
            missing_list = ", ".join(missing_users)
            raise CommandError(
                f"Thiếu tài khoản demo ({missing_list}). "
                "Vui lòng chạy 'python manage.py seed_demo_users' trước."
            )

        min_required_books = max(spec.line_count for spec in DEMO_RECEIPT_SPECS)
        books = _get_demo_books()
        if len(books) < min_required_books:
            raise CommandError(
                f"Chưa đủ dữ liệu sách mẫu từ seed_data (tìm thấy {len(books)}, "
                f"cần ít nhất {min_required_books}). "
                "Vui lòng chạy 'python manage.py seed_data' trước."
            )

        active_suppliers = _get_active_demo_suppliers()
        if not active_suppliers:
            raise CommandError(
                "Chưa có nhà cung cấp mẫu đang hợp tác. "
                "Vui lòng chạy 'python manage.py seed_suppliers' trước."
            )

        discontinued_books = [
            book
            for book in books
            if book.trang_thai_kinh_doanh == TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        ]
        creators = (users_by_name["inventory_demo"], users_by_name["admin_demo"])
        anchor_date = timezone.localdate()
        rng = random.Random(RANDOM_SEED)

        confirmed_count = 0
        draft_count = 0
        cancelled_count = 0

        for index, spec in enumerate(DEMO_RECEIPT_SPECS):
            creator = creators[index % 2]
            supplier_code = (
                active_suppliers[index % len(active_suppliers)].ma_nha_cung_cap
                if spec.has_supplier
                else None
            )
            note = f"{DEMO_NOTE_PREFIX} #{spec.key} – {spec.note}"
            lines = _select_lines(spec, books, discontinued_books, rng)
            created_at = _build_local_timestamp(
                anchor_date, spec.days_ago, spec.hour, spec.minute
            )

            receipt = create_import_receipt(
                user=creator,
                ma_nha_cung_cap=supplier_code,
                ghi_chu=note,
                lines=lines,
            )

            created_iso = created_at.isoformat()
            update_fields = {"ngay_tao": created_at}
            audit_backdates: list[tuple[str, datetime, dict[str, str] | None, dict[str, str]]] = [
                (AUDIT_ACTION_CREATE, created_at, None, {"ngay_tao": created_iso}),
            ]

            if spec.status == TrangThaiPhieuNhap.DA_XAC_NHAN:
                refreshed = PhieuNhap.objects.select_related("ma_nha_cung_cap").get(
                    pk=receipt.pk
                )
                confirm_token = compute_receipt_confirm_token(refreshed)
                confirm_import_receipt(
                    receipt.pk,
                    user=creator,
                    expected_token=confirm_token,
                )
                confirmed_at = created_at + timedelta(minutes=spec.action_offset_minutes)
                confirmed_iso = confirmed_at.isoformat()
                update_fields["ngay_xac_nhan"] = confirmed_at
                audit_backdates.append(
                    (
                        AUDIT_ACTION_CONFIRM,
                        confirmed_at,
                        {"ngay_tao": created_iso},
                        {"ngay_tao": created_iso, "ngay_xac_nhan": confirmed_iso},
                    )
                )
                confirmed_count += 1
            elif spec.status == TrangThaiPhieuNhap.DA_HUY:
                canceller = creators[(index + 1) % 2]
                cancel_import_receipt(
                    receipt.pk,
                    reason=spec.cancel_reason,
                    user=canceller,
                )
                cancelled_at = created_at + timedelta(minutes=spec.action_offset_minutes)
                cancelled_iso = cancelled_at.isoformat()
                update_fields["thoi_diem_huy"] = cancelled_at
                audit_backdates.append(
                    (
                        AUDIT_ACTION_CANCEL,
                        cancelled_at,
                        {"ngay_tao": created_iso},
                        {"ngay_tao": created_iso, "thoi_diem_huy": cancelled_iso},
                    )
                )
                cancelled_count += 1
            else:
                draft_count += 1

            PhieuNhap.objects.filter(pk=receipt.pk).update(**update_fields)
            for action, timestamp, before_updates, after_updates in audit_backdates:
                _backdate_audit_entry(
                    receipt.pk,
                    action,
                    timestamp=timestamp,
                    before_updates=before_updates,
                    after_updates=after_updates,
                )

        total_created = confirmed_count + draft_count + cancelled_count
        self.stdout.write(
            self.style.SUCCESS(
                f"Đã tạo {total_created} phiếu nhập mẫu "
                f"({confirmed_count} đã xác nhận, {draft_count} nháp, {cancelled_count} đã hủy)."
            )
        )
