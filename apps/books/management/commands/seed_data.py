"""Idempotent management command to populate sample catalog and book records."""

import unicodedata

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.books.models import (
    NhaXuatBan,
    Sach,
    SachTacGia,
    SachTheLoai,
    TacGia,
    TheLoai,
    TrangThaiSuDung,
)
from apps.books.seed_catalog import (
    SEED_AUTHORS,
    SEED_BOOKS,
    SEED_CATEGORIES,
    SEED_PUBLISHERS,
    compute_isbn13,
)
from apps.books.services import normalize_isbn


def _normalize_catalog_name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).lower()


def _next_free_code(
    prefix: str, width: int, start_number: int, reserved_codes: set[str]
) -> str:
    number = start_number
    while True:
        candidate = f"{prefix}{number:0{width}d}"
        if candidate not in reserved_codes:
            return candidate
        number += 1


def _format_catalog_summary(created: int, skipped: int, reassigned: int) -> str:
    if reassigned:
        return f"{created} created ({reassigned} reassigned) / {skipped} skipped"
    return f"{created} created / {skipped} skipped"


def _resolve_catalog_entries(
    *,
    model,
    pk_field: str,
    name_field: str,
    entries: tuple[tuple[str, str, str, str], ...],
    prefix: str,
    width: int,
    start_number: int,
) -> tuple[dict[str, str], int, int, int]:
    """Match catalog entries by normalized name; assign a free code on PK collision.

    Pre-existing records are never modified and never reused when their
    normalized name differs from the entry's intended name.
    """
    occupied_codes: set[str] = set()
    existing_name_by_code: dict[str, str] = {}
    existing_pk_by_name: dict[str, str] = {}
    for pk, name in model.objects.order_by("pk").values_list("pk", name_field):
        normalized = _normalize_catalog_name(name)
        occupied_codes.add(pk)
        existing_name_by_code[pk] = normalized
        existing_pk_by_name.setdefault(normalized, pk)

    reserved_codes = occupied_codes | {code for code, *_ in entries}
    code_map: dict[str, str] = {}
    to_create = []
    skipped = 0
    reassigned = 0

    for intended_code, name, status, description in entries:
        normalized_name = _normalize_catalog_name(name)
        if existing_name_by_code.get(intended_code) == normalized_name:
            resolved_pk = intended_code
        else:
            resolved_pk = existing_pk_by_name.get(normalized_name)

        if resolved_pk is not None:
            code_map[intended_code] = resolved_pk
            skipped += 1
            continue

        if intended_code in occupied_codes:
            target_code = _next_free_code(prefix, width, start_number, reserved_codes)
            reassigned += 1
        else:
            target_code = intended_code

        to_create.append(
            model(
                **{
                    pk_field: target_code,
                    name_field: name,
                    "trang_thai_su_dung": status,
                    "mo_ta": description,
                }
            )
        )
        occupied_codes.add(target_code)
        reserved_codes.add(target_code)
        existing_name_by_code[target_code] = normalized_name
        existing_pk_by_name[normalized_name] = target_code
        code_map[intended_code] = target_code

    if to_create:
        model.objects.bulk_create(to_create)

    return code_map, len(to_create), skipped, reassigned


class Command(BaseCommand):
    help = "Khoi tao du lieu mau cho phan he sach"

    @transaction.atomic
    def handle(self, *args, **options):
        # Legacy sample records kept intact for compatibility with existing fixtures/tests.
        nxb, nxb_created = NhaXuatBan.objects.get_or_create(
            ma_nha_xuat_ban="NXB01",
            defaults={"ten_nha_xuat_ban": "NXB Minh họa"},
        )
        tg1, tg1_created = TacGia.objects.get_or_create(
            ma_tac_gia="TG01",
            defaults={"ten_tac_gia": "Nguyễn Minh"},
        )
        tg2, tg2_created = TacGia.objects.get_or_create(
            ma_tac_gia="TG02",
            defaults={"ten_tac_gia": "Trần Anh"},
        )
        tl1, tl1_created = TheLoai.objects.get_or_create(
            ma_the_loai="TL01",
            defaults={"ten_the_loai": "Văn học"},
        )
        tl2, tl2_created = TheLoai.objects.get_or_create(
            ma_the_loai="TL02",
            defaults={"ten_the_loai": "Công nghệ thông tin"},
        )
        sach1, s1_created = Sach.objects.get_or_create(
            ma_sach="S01",
            defaults={
                "isbn": "9780306406157",
                "ten_sach": "Sách văn học mẫu",
                "nam_xuat_ban": 2024,
                "gia_ban_hien_hanh": 100000,
                "nha_xuat_ban": nxb,
            },
        )
        sach2, s2_created = Sach.objects.get_or_create(
            ma_sach="S02",
            defaults={
                "isbn": "9780132350884",
                "ten_sach": "Sách lập trình mẫu",
                "nam_xuat_ban": 2025,
                "gia_ban_hien_hanh": 150000,
                "nha_xuat_ban": nxb,
            },
        )
        SachTacGia.objects.get_or_create(sach=sach1, tac_gia=tg1)
        SachTacGia.objects.get_or_create(sach=sach2, tac_gia=tg2)
        SachTheLoai.objects.get_or_create(sach=sach1, the_loai=tl1)
        SachTheLoai.objects.get_or_create(sach=sach2, the_loai=tl2)

        publisher_code_map, pub_created, pub_skipped, pub_reassigned = (
            _resolve_catalog_entries(
                model=NhaXuatBan,
                pk_field="ma_nha_xuat_ban",
                name_field="ten_nha_xuat_ban",
                entries=SEED_PUBLISHERS,
                prefix="NXB",
                width=2,
                start_number=2,
            )
        )

        # If legacy TL01/TL02 codes hold unrelated names, resolve the intended names
        # separately so newly seeded books still link to matching categories.
        legacy_category_fallbacks = tuple(
            (legacy_code, expected_name, TrangThaiSuDung.DANG_SU_DUNG, "")
            for legacy_obj, legacy_code, expected_name in (
                (tl1, "TL01", "Văn học"),
                (tl2, "TL02", "Công nghệ thông tin"),
            )
            if _normalize_catalog_name(legacy_obj.ten_the_loai)
            != _normalize_catalog_name(expected_name)
        )
        category_code_map, cat_created, cat_skipped, cat_reassigned = (
            _resolve_catalog_entries(
                model=TheLoai,
                pk_field="ma_the_loai",
                name_field="ten_the_loai",
                entries=legacy_category_fallbacks + SEED_CATEGORIES,
                prefix="TL",
                width=2,
                start_number=3,
            )
        )
        category_code_map.setdefault("TL01", tl1.pk)
        category_code_map.setdefault("TL02", tl2.pk)

        author_code_map, author_created, author_skipped, author_reassigned = (
            _resolve_catalog_entries(
                model=TacGia,
                pk_field="ma_tac_gia",
                name_field="ten_tac_gia",
                entries=SEED_AUTHORS,
                prefix="TG",
                width=3,
                start_number=3,
            )
        )
        author_pk_by_name = {
            name: author_code_map[code] for code, name, *_ in SEED_AUTHORS
        }

        publishers_created = int(nxb_created) + pub_created
        publishers_skipped = int(not nxb_created) + pub_skipped
        categories_created = int(tl1_created) + int(tl2_created) + cat_created
        categories_skipped = int(not tl1_created) + int(not tl2_created) + cat_skipped
        authors_created = int(tg1_created) + int(tg2_created) + author_created
        authors_skipped = int(not tg1_created) + int(not tg2_created) + author_skipped
        books_created = int(s1_created) + int(s2_created)
        books_skipped = int(not s1_created) + int(not s2_created)

        # Books and M2M links (skip completely when code or normalized ISBN already exists).
        existing_book_codes = set(Sach.objects.values_list("ma_sach", flat=True))
        existing_isbns = {
            normalize_isbn(isbn)
            for isbn in Sach.objects.values_list("isbn", flat=True)
        }
        new_books: list[Sach] = []
        new_book_authors: list[SachTacGia] = []
        new_book_categories: list[SachTheLoai] = []

        for index, (
            ten_sach,
            author_names,
            publisher_code,
            category_codes,
            nam_xuat_ban,
            gia_ban_hien_hanh,
            trang_thai_kinh_doanh,
            mo_ta,
        ) in enumerate(SEED_BOOKS, start=1):
            ma_sach = f"S{index:06d}"
            isbn = compute_isbn13(index)
            if ma_sach in existing_book_codes or isbn in existing_isbns:
                books_skipped += 1
                continue

            new_books.append(
                Sach(
                    ma_sach=ma_sach,
                    isbn=isbn,
                    ten_sach=ten_sach,
                    nam_xuat_ban=nam_xuat_ban,
                    gia_ban_hien_hanh=gia_ban_hien_hanh,
                    trang_thai_kinh_doanh=trang_thai_kinh_doanh,
                    mo_ta=mo_ta,
                    nha_xuat_ban_id=publisher_code_map[publisher_code],
                )
            )
            existing_book_codes.add(ma_sach)
            existing_isbns.add(isbn)

            for author_pk in dict.fromkeys(
                author_pk_by_name[name] for name in author_names
            ):
                new_book_authors.append(
                    SachTacGia(sach_id=ma_sach, tac_gia_id=author_pk)
                )
            for category_pk in dict.fromkeys(
                category_code_map[code] for code in category_codes
            ):
                new_book_categories.append(
                    SachTheLoai(sach_id=ma_sach, the_loai_id=category_pk)
                )

        if new_books:
            Sach.objects.bulk_create(new_books)
            SachTacGia.objects.bulk_create(new_book_authors)
            SachTheLoai.objects.bulk_create(new_book_categories)
            books_created += len(new_books)

        self.stdout.write(
            f"Summary: books {books_created} created / {books_skipped} skipped, "
            f"publishers {_format_catalog_summary(publishers_created, publishers_skipped, pub_reassigned)}, "
            f"categories {_format_catalog_summary(categories_created, categories_skipped, cat_reassigned)}, "
            f"authors {_format_catalog_summary(authors_created, authors_skipped, author_reassigned)}."
        )
        self.stdout.write(self.style.SUCCESS("Seed data successfully!"))
