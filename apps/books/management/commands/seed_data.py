"""Idempotent management command to populate sample catalog and book records."""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.books.models import (
    NhaXuatBan,
    Sach,
    SachTacGia,
    SachTheLoai,
    TacGia,
    TheLoai,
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
    return value.strip().lower()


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

        publishers_created = int(nxb_created)
        publishers_skipped = int(not nxb_created)
        categories_created = int(tl1_created) + int(tl2_created)
        categories_skipped = int(not tl1_created) + int(not tl2_created)
        authors_created = int(tg1_created) + int(tg2_created)
        authors_skipped = int(not tg1_created) + int(not tg2_created)
        books_created = int(s1_created) + int(s2_created)
        books_skipped = int(not s1_created) + int(not s2_created)

        # Publishers (guard against both PK and Lower(Trim(ten_nha_xuat_ban)) conflicts).
        existing_publishers = list(NhaXuatBan.objects.all())
        publisher_by_code = {item.pk: item.pk for item in existing_publishers}
        publisher_by_name = {
            _normalize_catalog_name(item.ten_nha_xuat_ban): item.pk
            for item in existing_publishers
        }
        publisher_code_map: dict[str, str] = {"NXB01": nxb.pk}
        new_publishers: list[NhaXuatBan] = []
        for code, name, status, description in SEED_PUBLISHERS:
            normalized_name = _normalize_catalog_name(name)
            existing_pk = publisher_by_code.get(code) or publisher_by_name.get(
                normalized_name
            )
            if existing_pk is not None:
                publisher_code_map[code] = existing_pk
                publishers_skipped += 1
                continue
            new_publishers.append(
                NhaXuatBan(
                    ma_nha_xuat_ban=code,
                    ten_nha_xuat_ban=name,
                    trang_thai_su_dung=status,
                    mo_ta=description,
                )
            )
            publisher_by_code[code] = code
            publisher_by_name[normalized_name] = code
            publisher_code_map[code] = code
        if new_publishers:
            NhaXuatBan.objects.bulk_create(new_publishers)
            publishers_created += len(new_publishers)

        # Categories (reuse TL01/TL02 and guard against PK and normalized-name conflicts).
        existing_categories = list(TheLoai.objects.all())
        category_by_code = {item.pk: item.pk for item in existing_categories}
        category_by_name = {
            _normalize_catalog_name(item.ten_the_loai): item.pk
            for item in existing_categories
        }
        category_code_map: dict[str, str] = {"TL01": tl1.pk, "TL02": tl2.pk}
        new_categories: list[TheLoai] = []
        for code, name, status, description in SEED_CATEGORIES:
            normalized_name = _normalize_catalog_name(name)
            existing_pk = category_by_code.get(code) or category_by_name.get(
                normalized_name
            )
            if existing_pk is not None:
                category_code_map[code] = existing_pk
                categories_skipped += 1
                continue
            new_categories.append(
                TheLoai(
                    ma_the_loai=code,
                    ten_the_loai=name,
                    trang_thai_su_dung=status,
                    mo_ta=description,
                )
            )
            category_by_code[code] = code
            category_by_name[normalized_name] = code
            category_code_map[code] = code
        if new_categories:
            TheLoai.objects.bulk_create(new_categories)
            categories_created += len(new_categories)

        # Authors.
        existing_author_codes = set(TacGia.objects.values_list("ma_tac_gia", flat=True))
        author_pk_by_name: dict[str, str] = {}
        new_authors: list[TacGia] = []
        for code, name, status, description in SEED_AUTHORS:
            author_pk_by_name[name] = code
            if code in existing_author_codes:
                authors_skipped += 1
                continue
            new_authors.append(
                TacGia(
                    ma_tac_gia=code,
                    ten_tac_gia=name,
                    trang_thai_su_dung=status,
                    mo_ta=description,
                )
            )
            existing_author_codes.add(code)
        if new_authors:
            TacGia.objects.bulk_create(new_authors)
            authors_created += len(new_authors)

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
            f"publishers {publishers_created} created / {publishers_skipped} skipped, "
            f"categories {categories_created} created / {categories_skipped} skipped, "
            f"authors {authors_created} created / {authors_skipped} skipped."
        )
        self.stdout.write(self.style.SUCCESS("Seed data successfully!"))
