import html
from html.parser import HTMLParser
from io import StringIO
import json
import re
from types import SimpleNamespace
from unittest.mock import patch

from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, OperationalError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse
from django.utils import timezone

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books import views as book_views
from apps.books.forms import (
    DISCONTINUED_LOCKED_FIELDS,
    BookForm,
    BookSearchForm,
    CatalogChoiceIterator,
)
from apps.books.search import (
    LOAD_ERROR_MESSAGE,
    SORT_CHOICES,
    STATUS_FILTER_CHOICES,
    BookSearchCriteria,
    format_stock,
    format_vnd,
    normalize_search_text,
    query_books,
)
from apps.books.seed_catalog import compute_isbn13
from apps.books.services import (
    BOOK_DISCONTINUED_EDIT_MESSAGE,
    DELETE_BLOCKED_MESSAGE,
    DELETE_STALE_MESSAGE,
    MAX_BOOK_PRICE,
    SAVE_ERROR_MESSAGE,
    BookDeleteBlockedError,
    BookDeleteStaleError,
    BookDiscontinuedEditError,
    BookStaleError,
    build_book_snapshot,
    compute_book_delete_token,
    compute_book_identity_token,
    create_book,
    delete_book,
    generate_next_book_code,
    get_delete_blockers,
    is_valid_isbn,
    is_valid_isbn13,
    normalize_isbn,
    update_book,
)
from apps.common.models import NhatKyThaoTac
from apps.inventory.models import TonKho
from apps.inventory.services import cong_ton_kho, lay_so_luong_ton, tru_ton_kho

from .models import (
    NhaXuatBan,
    Sach,
    SachTacGia,
    SachTheLoai,
    TacGia,
    TheLoai,
    TrangThaiKinhDoanh,
    TrangThaiSuDung,
)

User = get_user_model()


class BooksModelTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.nxb = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB01",
            ten_nha_xuat_ban="NXB Test"
        )

        cls.tac_gia = TacGia.objects.create(
            ma_tac_gia="TG01",
            ten_tac_gia="Tác giả Test"
        )

        cls.the_loai = TheLoai.objects.create(
            ma_the_loai="TL01",
            ten_the_loai="Công nghệ"
        )

        cls.sach = Sach.objects.create(
            ma_sach="S01",
            isbn="9780306406157",
            ten_sach="Sách kiểm thử",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=100000,
            nha_xuat_ban=cls.nxb
        )

        cls.sach.tac_gia.add(cls.tac_gia)
        cls.sach.the_loai.add(cls.the_loai)

    # TC-01
    def test_create_publisher(self):
        self.assertEqual(NhaXuatBan.objects.count(), 1)

    # TC-02
    def test_create_author(self):
        self.assertEqual(TacGia.objects.count(), 1)

    # TC-03
    def test_create_category(self):
        self.assertEqual(TheLoai.objects.count(), 1)

    # TC-04
    def test_create_book(self):
        sach = Sach.objects.get(ma_sach="S01")
        self.assertEqual(sach.ten_sach, "Sách kiểm thử")

    # TC-05
    def test_default_status(self):
        self.assertEqual(
            self.sach.trang_thai_kinh_doanh,
            "DANG_KINH_DOANH"
        )

        self.assertEqual(
            self.nxb.trang_thai_su_dung,
            "DANG_SU_DUNG"
        )

    # TC-06
    def test_duplicate_isbn(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Sach.objects.create(
                    ma_sach="S02",
                    isbn=self.sach.isbn,
                    ten_sach="Sách trùng ISBN",
                    nam_xuat_ban=2024,
                    gia_ban_hien_hanh=50000,
                    nha_xuat_ban=self.nxb
                )

    # TC-07
    def test_negative_price(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Sach.objects.filter(
                    pk=self.sach.pk
                ).update(
                    gia_ban_hien_hanh=-1000
                )

    # TC-08
    def test_book_author_relationship(self):
        self.assertIn(
            self.tac_gia,
            self.sach.tac_gia.all()
        )

    # TC-09
    def test_book_category_relationship(self):
        self.assertIn(
            self.the_loai,
            self.sach.the_loai.all()
        )

    # TC-10
    def test_protect_publisher(self):
        with self.assertRaises(ProtectedError):
            self.nxb.delete()

    # TC-11
    def test_update_book(self):
        self.sach.gia_ban_hien_hanh = 150000
        self.sach.save()
        self.sach.refresh_from_db()

        self.assertEqual(
            self.sach.gia_ban_hien_hanh,
            150000
        )

    # TC-12
    def test_duplicate_book_author(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SachTacGia.objects.create(
                    sach=self.sach,
                    tac_gia=self.tac_gia
                )


class SeedDataTests(TestCase):

    # TC-13
    def test_seed_data(self):
        out = StringIO()
        call_command("seed_data", stdout=out, no_color=True)
        output_lines = [line.strip() for line in out.getvalue().splitlines() if line.strip()]

        self.assertIn("created", output_lines[-2])
        self.assertIn("skipped", output_lines[-2])
        self.assertEqual(output_lines[-1], "Seed data successfully!")

        # Legacy fixtures remain unchanged.
        s01 = Sach.objects.get(ma_sach="S01")
        s02 = Sach.objects.get(ma_sach="S02")
        self.assertEqual(s01.isbn, "9780306406157")
        self.assertEqual(s01.ten_sach, "Sách văn học mẫu")
        self.assertEqual(s01.nha_xuat_ban_id, "NXB01")
        self.assertEqual(list(s01.tac_gia.values_list("pk", flat=True)), ["TG01"])
        self.assertEqual(list(s01.the_loai.values_list("pk", flat=True)), ["TL01"])
        self.assertEqual(s02.isbn, "9780132350884")
        self.assertEqual(s02.ten_sach, "Sách lập trình mẫu")
        self.assertEqual(s02.nha_xuat_ban_id, "NXB01")
        self.assertEqual(list(s02.tac_gia.values_list("pk", flat=True)), ["TG02"])
        self.assertEqual(list(s02.the_loai.values_list("pk", flat=True)), ["TL02"])

        self.assertEqual(Sach.objects.count(), 202)
        seeded_books = list(
            Sach.objects.exclude(pk__in=("S01", "S02"))
            .prefetch_related("tac_gia", "the_loai")
            .order_by("ma_sach")
        )
        self.assertEqual(len(seeded_books), 200)

        code_pattern = re.compile(r"^S\d{6}$")
        expected_codes = [f"S{index:06d}" for index in range(1, 201)]
        actual_codes = [book.ma_sach for book in seeded_books]
        self.assertTrue(all(code_pattern.fullmatch(code) for code in actual_codes))
        self.assertEqual(actual_codes, expected_codes)
        self.assertEqual(generate_next_book_code(), "S000201")

        # Unique, valid, deterministic ISBN-13 values disjoint from legacy books.
        all_isbns = list(Sach.objects.values_list("isbn", flat=True))
        self.assertEqual(len(set(all_isbns)), 202)
        for index, book in enumerate(seeded_books, start=1):
            self.assertEqual(book.isbn, compute_isbn13(index))
            self.assertTrue(is_valid_isbn13(book.isbn))
            self.assertNotIn(book.isbn, {s01.isbn, s02.isbn})

        # Titles are unique and include all required flagship works.
        titles = [book.ten_sach for book in seeded_books]
        self.assertEqual(len(set(titles)), 200)
        self.assertEqual(len({normalize_search_text(title) for title in titles}), 200)
        titles_by_name = {book.ten_sach: book for book in seeded_books}
        for required_title in (
            "Đắc nhân tâm",
            "Dế Mèn phiêu lưu ký",
            "Số đỏ",
            "Mắt biếc",
            "Cho tôi xin một vé đi tuổi thơ",
        ):
            self.assertIn(required_title, titles_by_name)

        current_year = timezone.localdate().year
        multi_author_count = 0
        multi_category_count = 0
        discontinued_count = 0
        for book in seeded_books:
            author_count = len(book.tac_gia.all())
            category_count = len(book.the_loai.all())
            self.assertGreaterEqual(author_count, 1)
            self.assertGreaterEqual(category_count, 1)
            self.assertTrue(bool(book.nha_xuat_ban_id))
            self.assertGreaterEqual(book.nam_xuat_ban, 1)
            self.assertLessEqual(book.nam_xuat_ban, current_year)
            self.assertGreaterEqual(book.gia_ban_hien_hanh, 30000)
            self.assertLessEqual(book.gia_ban_hien_hanh, 600000)
            self.assertEqual(book.gia_ban_hien_hanh % 1000, 0)
            self.assertTrue(bool((book.mo_ta or "").strip()))
            if author_count >= 2:
                multi_author_count += 1
            if category_count >= 2:
                multi_category_count += 1
            if book.trang_thai_kinh_doanh == TrangThaiKinhDoanh.NGUNG_KINH_DOANH:
                discontinued_count += 1

        self.assertGreaterEqual(TacGia.objects.count(), 100)
        self.assertGreaterEqual(multi_author_count, 5)
        self.assertGreaterEqual(multi_category_count, 20)
        self.assertGreaterEqual(discontinued_count, 15)
        self.assertLessEqual(discontinued_count, 25)
        self.assertEqual(
            titles_by_name["Số đỏ"].trang_thai_kinh_doanh,
            TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
        )
        self.assertEqual(
            titles_by_name["Cho tôi xin một vé đi tuổi thơ"].trang_thai_kinh_doanh,
            TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
        )
        self.assertGreaterEqual(
            titles_by_name["You Don't Know JS Yet: Get Started"].nam_xuat_ban,
            2020,
        )

        # Inactive catalog entries exist and are linked to seeded books for AF-04 demos.
        self.assertTrue(
            TacGia.objects.filter(
                trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
                danh_sach_sach__isnull=False,
            ).exists()
        )
        self.assertTrue(
            TheLoai.objects.filter(
                trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
                danh_sach_sach__isnull=False,
            ).exists()
        )
        self.assertTrue(
            NhaXuatBan.objects.filter(
                trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
                danh_sach_sach__isnull=False,
            ).exists()
        )

        # Consistent zero-padded catalog codes beyond the legacy rows.
        for code in NhaXuatBan.objects.exclude(pk="NXB01").values_list("pk", flat=True):
            self.assertRegex(code, r"^NXB\d{2}$")
        for code in TacGia.objects.exclude(pk__in=("TG01", "TG02")).values_list("pk", flat=True):
            self.assertRegex(code, r"^TG\d{3}$")
        for code in TheLoai.objects.exclude(pk__in=("TL01", "TL02")).values_list("pk", flat=True):
            self.assertRegex(code, r"^TL\d{2}$")

    # TC-14
    def test_seed_data_no_duplicates(self):
        call_command("seed_data", stdout=StringIO())
        first_counts = (
            Sach.objects.count(),
            TacGia.objects.count(),
            TheLoai.objects.count(),
            NhaXuatBan.objects.count(),
            SachTacGia.objects.count(),
            SachTheLoai.objects.count(),
        )
        first_isbns = dict(Sach.objects.values_list("ma_sach", "isbn"))

        second_out = StringIO()
        call_command("seed_data", stdout=second_out, no_color=True)
        second_counts = (
            Sach.objects.count(),
            TacGia.objects.count(),
            TheLoai.objects.count(),
            NhaXuatBan.objects.count(),
            SachTacGia.objects.count(),
            SachTheLoai.objects.count(),
        )

        self.assertEqual(second_counts, first_counts)
        self.assertEqual(dict(Sach.objects.values_list("ma_sach", "isbn")), first_isbns)
        self.assertIn("books 0 created / 202 skipped", second_out.getvalue())
        self.assertIn("Seed data successfully!", second_out.getvalue())

    def test_seed_data_skips_preexisting_book_code_without_modifying_links(self):
        custom_pub = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-USER",
            ten_nha_xuat_ban="NXB Người dùng",
        )
        custom_author = TacGia.objects.create(
            ma_tac_gia="TG-USER",
            ten_tac_gia="Tác giả Người dùng",
        )
        custom_category = TheLoai.objects.create(
            ma_the_loai="TL-USER",
            ten_the_loai="Thể loại Người dùng",
        )
        existing = Sach.objects.create(
            ma_sach="S000001",
            isbn="9786049999992",
            ten_sach="Sách tạo sẵn trước khi seed",
            nam_xuat_ban=2025,
            gia_ban_hien_hanh=123000,
            mo_ta="Giữ nguyên bản ghi này.",
            nha_xuat_ban=custom_pub,
        )
        existing.tac_gia.add(custom_author)
        existing.the_loai.add(custom_category)

        call_command("seed_data", stdout=StringIO())

        self.assertEqual(Sach.objects.count(), 202)
        existing.refresh_from_db()
        self.assertEqual(existing.isbn, "9786049999992")
        self.assertEqual(existing.ten_sach, "Sách tạo sẵn trước khi seed")
        self.assertEqual(existing.nam_xuat_ban, 2025)
        self.assertEqual(existing.gia_ban_hien_hanh, 123000)
        self.assertEqual(existing.mo_ta, "Giữ nguyên bản ghi này.")
        self.assertEqual(existing.nha_xuat_ban_id, "NXB-USER")
        self.assertEqual(list(existing.tac_gia.values_list("pk", flat=True)), ["TG-USER"])
        self.assertEqual(list(existing.the_loai.values_list("pk", flat=True)), ["TL-USER"])

    def test_seed_data_skips_book_when_seeded_isbn_already_exists(self):
        custom_pub = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-ISBN",
            ten_nha_xuat_ban="NXB Trùng ISBN",
        )
        conflicting_isbn = compute_isbn13(5)
        custom_book = Sach.objects.create(
            ma_sach="BK-EXISTING-ISBN",
            isbn=conflicting_isbn,
            ten_sach="Sách giữ ISBN trùng",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=99000,
            nha_xuat_ban=custom_pub,
        )

        call_command("seed_data", stdout=StringIO())

        self.assertFalse(Sach.objects.filter(ma_sach="S000005").exists())
        self.assertEqual(Sach.objects.count(), 202)
        custom_book.refresh_from_db()
        self.assertEqual(custom_book.ten_sach, "Sách giữ ISBN trùng")
        self.assertEqual(custom_book.isbn, conflicting_isbn)
        self.assertEqual(custom_book.tac_gia.count(), 0)
        self.assertEqual(custom_book.the_loai.count(), 0)

    def test_seed_data_reuses_catalog_items_matching_normalized_name(self):
        NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-EXISTING",
            ten_nha_xuat_ban="  nxb trẻ  ",
        )
        TheLoai.objects.create(
            ma_the_loai="TL-EXISTING",
            ten_the_loai="  KỸ NĂNG SỐNG ",
        )

        call_command("seed_data", stdout=StringIO())

        self.assertFalse(NhaXuatBan.objects.filter(ma_nha_xuat_ban="NXB03").exists())
        self.assertFalse(TheLoai.objects.filter(ma_the_loai="TL06").exists())
        self.assertEqual(Sach.objects.get(ten_sach="Mắt biếc").nha_xuat_ban_id, "NXB-EXISTING")
        self.assertIn(
            "TL-EXISTING",
            Sach.objects.get(ten_sach="Đắc nhân tâm").the_loai.values_list("pk", flat=True),
        )

    def test_seed_data_reassigns_colliding_author_code_idempotently(self):
        unrelated = TacGia.objects.create(
            ma_tac_gia="TG003",
            ten_tac_gia="Tác giả chiếm mã",
        )

        first_out = StringIO()
        call_command("seed_data", stdout=first_out, no_color=True)

        unrelated.refresh_from_db()
        self.assertEqual(unrelated.ten_tac_gia, "Tác giả chiếm mã")
        self.assertEqual(unrelated.danh_sach_sach.count(), 0)

        tat_den = Sach.objects.get(ten_sach="Tắt đèn")
        linked_authors = list(tat_den.tac_gia.all())
        self.assertEqual(len(linked_authors), 1)
        self.assertNotEqual(linked_authors[0].pk, "TG003")
        self.assertEqual(linked_authors[0].ten_tac_gia, "Ngô Tất Tố")
        self.assertIn("1 reassigned", first_out.getvalue())

        first_counts = (
            Sach.objects.count(),
            TacGia.objects.count(),
            TheLoai.objects.count(),
            NhaXuatBan.objects.count(),
            SachTacGia.objects.count(),
            SachTheLoai.objects.count(),
        )
        second_out = StringIO()
        call_command("seed_data", stdout=second_out, no_color=True)
        second_counts = (
            Sach.objects.count(),
            TacGia.objects.count(),
            TheLoai.objects.count(),
            NhaXuatBan.objects.count(),
            SachTacGia.objects.count(),
            SachTheLoai.objects.count(),
        )
        self.assertEqual(second_counts, first_counts)
        self.assertIn("books 0 created / 202 skipped", second_out.getvalue())

    def test_seed_data_prefers_matching_author_name_when_code_collides(self):
        unrelated = TacGia.objects.create(
            ma_tac_gia="TG003",
            ten_tac_gia="Tác giả khác",
        )
        existing_same = TacGia.objects.create(
            ma_tac_gia="TG-EXISTING",
            ten_tac_gia="  NGÔ   TẤT TỐ  ",
        )

        call_command("seed_data", stdout=StringIO(), no_color=True)

        unrelated.refresh_from_db()
        existing_same.refresh_from_db()
        self.assertEqual(unrelated.ten_tac_gia, "Tác giả khác")
        self.assertEqual(unrelated.danh_sach_sach.count(), 0)
        self.assertEqual(existing_same.ten_tac_gia, "  NGÔ   TẤT TỐ  ")

        tat_den = Sach.objects.get(ten_sach="Tắt đèn")
        self.assertEqual(
            list(tat_den.tac_gia.values_list("pk", flat=True)),
            ["TG-EXISTING"],
        )
        self.assertFalse(TacGia.objects.filter(ten_tac_gia="Ngô Tất Tố").exists())

    def test_seed_data_reassigns_colliding_publisher_and_category_codes_idempotently(self):
        unrelated_pub = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB03",
            ten_nha_xuat_ban="NXB Chiếm mã",
        )
        unrelated_cat = TheLoai.objects.create(
            ma_the_loai="TL06",
            ten_the_loai="Thể loại Chiếm mã",
        )
        unrelated_tl02 = TheLoai.objects.create(
            ma_the_loai="TL02",
            ten_the_loai="Ẩm thực",
        )

        first_out = StringIO()
        call_command("seed_data", stdout=first_out, no_color=True)

        unrelated_pub.refresh_from_db()
        unrelated_cat.refresh_from_db()
        unrelated_tl02.refresh_from_db()
        self.assertEqual(unrelated_pub.ten_nha_xuat_ban, "NXB Chiếm mã")
        self.assertEqual(unrelated_pub.danh_sach_sach.count(), 0)
        self.assertEqual(unrelated_cat.ten_the_loai, "Thể loại Chiếm mã")
        self.assertEqual(unrelated_cat.danh_sach_sach.count(), 0)
        self.assertEqual(unrelated_tl02.ten_the_loai, "Ẩm thực")

        mat_biec = Sach.objects.select_related("nha_xuat_ban").get(ten_sach="Mắt biếc")
        self.assertNotEqual(mat_biec.nha_xuat_ban_id, "NXB03")
        self.assertEqual(mat_biec.nha_xuat_ban.ten_nha_xuat_ban, "NXB Trẻ")

        dac_nhan_tam = Sach.objects.get(ten_sach="Đắc nhân tâm")
        dnt_cats = dict(dac_nhan_tam.the_loai.values_list("pk", "ten_the_loai"))
        self.assertNotIn("TL06", dnt_cats)
        self.assertIn("Kỹ năng sống", dnt_cats.values())

        clean_code = Sach.objects.get(ten_sach="Clean Code")
        cc_cats = dict(clean_code.the_loai.values_list("pk", "ten_the_loai"))
        self.assertNotIn("TL02", cc_cats)
        self.assertEqual(list(cc_cats.values()), ["Công nghệ thông tin"])

        self.assertIn("publishers 12 created (1 reassigned)", first_out.getvalue())
        self.assertIn("categories 17 created (2 reassigned)", first_out.getvalue())

        first_counts = (
            Sach.objects.count(),
            TacGia.objects.count(),
            TheLoai.objects.count(),
            NhaXuatBan.objects.count(),
            SachTacGia.objects.count(),
            SachTheLoai.objects.count(),
        )
        call_command("seed_data", stdout=StringIO(), no_color=True)
        second_counts = (
            Sach.objects.count(),
            TacGia.objects.count(),
            TheLoai.objects.count(),
            NhaXuatBan.objects.count(),
            SachTacGia.objects.count(),
            SachTheLoai.objects.count(),
        )
        self.assertEqual(second_counts, first_counts)


class BookSearchHelpersTests(TestCase):
    def test_normalize_search_text_handles_vietnamese_diacritics_and_whitespace(self):
        self.assertEqual(normalize_search_text("Nguyễn Minh"), "nguyen minh")
        self.assertEqual(normalize_search_text("NGUYỄN"), "nguyen")
        self.assertEqual(normalize_search_text("Đắc Nhân Tâm"), "dac nhan tam")
        self.assertEqual(normalize_search_text("  đắc   nhân\ttâm "), "dac nhan tam")
        self.assertEqual(normalize_search_text("Nguye\u0302\u0303n"), "nguyen")

    def test_format_vnd_uses_dot_thousands_separators(self):
        self.assertEqual(format_vnd(68000), "68.000 ₫")
        self.assertEqual(format_vnd(100000), "100.000 ₫")
        self.assertEqual(format_vnd(1250000), "1.250.000 ₫")


class PriceInputStepTests(TestCase):
    def test_search_price_inputs_step_by_ten_thousand_from_zero(self):
        form = BookSearchForm()
        for name in ("gia_tu", "gia_den"):
            attrs = form.fields[name].widget.attrs
            self.assertEqual(attrs["step"], "10000")
            self.assertEqual(str(attrs["min"]), "0")

    def test_book_price_input_steps_by_ten_thousand_from_zero(self):
        attrs = BookForm().fields["gia_ban_hien_hanh"].widget.attrs
        self.assertEqual(attrs["step"], "10000")
        self.assertEqual(attrs["min"], "0")

    def test_search_accepts_price_not_multiple_of_step(self):
        form = BookSearchForm(data={"gia_tu": "89000", "gia_den": "123456"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["gia_tu"], 89000)
        self.assertEqual(form.cleaned_data["gia_den"], 123456)


class BookSearchViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        def make_user(username, roles=(), is_superuser=False):
            if is_superuser:
                user = User.objects.create_superuser(
                    username=username,
                    email=f"{username}@example.com",
                    password="Password@123",
                )
            else:
                user = User.objects.create_user(
                    username=username,
                    password="Password@123",
                )
            for role in roles:
                user.groups.add(Group.objects.get(name=role))
            return user

        cls.admin_user = make_user("bk_admin", roles=(ADMIN,))
        cls.sales_user = make_user("bk_sales", roles=(SALES,))
        cls.inv_user = make_user("bk_inv", roles=(INVENTORY,))
        cls.multi_user = make_user("bk_multi", roles=(SALES, INVENTORY))
        cls.super_user = make_user("bk_super", is_superuser=True)
        cls.no_role_user = make_user("bk_none")

        cls.nxb_tre = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-TRE",
            ten_nha_xuat_ban="NXB Trẻ",
        )
        cls.nxb_kd = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-KD",
            ten_nha_xuat_ban="NXB Kim Đồng",
        )

        cls.tg_minh = TacGia.objects.create(
            ma_tac_gia="TG-01",
            ten_tac_gia="Nguyễn Minh",
        )
        cls.tg_carnegie = TacGia.objects.create(
            ma_tac_gia="TG-02",
            ten_tac_gia="Dale Carnegie",
        )
        cls.tg_lan = TacGia.objects.create(
            ma_tac_gia="TG-03",
            ten_tac_gia="Trần Ngọc Lan",
        )

        cls.tl_vh = TheLoai.objects.create(
            ma_the_loai="TL-VH",
            ten_the_loai="Văn học",
        )
        cls.tl_kn = TheLoai.objects.create(
            ma_the_loai="TL-KN",
            ten_the_loai="Kỹ năng sống",
        )
        cls.tl_cu = TheLoai.objects.create(
            ma_the_loai="TL-CU",
            ten_the_loai="Thể loại cũ",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )

        cls.book_vh = Sach.objects.create(
            ma_sach="BK-001",
            isbn="9786041000001",
            ten_sach="Chuyện phố nhỏ",
            nam_xuat_ban=2023,
            gia_ban_hien_hanh=80000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
            mo_ta="Tập truyện ngắn về Hà Nội.\nBản in lần hai.",
            nha_xuat_ban=cls.nxb_tre,
        )
        cls.book_vh.tac_gia.add(cls.tg_minh, cls.tg_lan)
        cls.book_vh.the_loai.add(cls.tl_vh, cls.tl_cu)

        cls.book_dac = Sach.objects.create(
            ma_sach="BK-002",
            isbn="9786041000002",
            ten_sach="Đắc Nhân Tâm",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=120000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
            mo_ta="",
            nha_xuat_ban=cls.nxb_tre,
        )
        cls.book_dac.tac_gia.add(cls.tg_carnegie)
        cls.book_dac.the_loai.add(cls.tl_kn)

        cls.book_high = Sach.objects.create(
            ma_sach="BK-003",
            isbn="9786041000003",
            ten_sach="Cẩm nang thiết kế hệ thống",
            nam_xuat_ban=2025,
            gia_ban_hien_hanh=250000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
            nha_xuat_ban=cls.nxb_kd,
        )
        cls.book_high.tac_gia.add(cls.tg_lan)
        cls.book_high.the_loai.add(cls.tl_kn)

        cls.book_stopped = Sach.objects.create(
            ma_sach="BK-004",
            isbn="9786041000004",
            ten_sach="Ấn bản ngừng phát hành",
            nam_xuat_ban=2020,
            gia_ban_hien_hanh=100000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            mo_ta="Không còn kinh doanh.",
            nha_xuat_ban=cls.nxb_kd,
        )
        cls.book_stopped.tac_gia.add(cls.tg_minh)
        cls.book_stopped.the_loai.add(cls.tl_vh)

    def _result_codes(self, response):
        return [row["ma_sach"] for row in response.context["book_rows"]]

    def test_anonymous_user_redirected_to_login(self):
        login_url = reverse("login")
        for url in (
            reverse("books:search"),
            reverse("books:detail", kwargs={"ma_sach": self.book_vh.ma_sach}),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertRedirects(
                    response,
                    f"{login_url}?next={url}",
                    fetch_redirect_response=False,
                )

    def test_user_without_role_receives_403_without_book_data(self):
        self.client.force_login(self.no_role_user)
        for url in (
            reverse("books:search"),
            reverse("books:detail", kwargs={"ma_sach": self.book_vh.ma_sach}),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 403)
                self.assertNotContains(response, self.book_vh.ten_sach, status_code=403)
                self.assertNotContains(response, self.book_vh.isbn, status_code=403)

    def test_non_get_methods_return_405(self):
        self.client.force_login(self.admin_user)
        urls = (
            reverse("books:search"),
            reverse("books:detail", kwargs={"ma_sach": self.book_vh.ma_sach}),
        )
        for url in urls:
            for method in ("post", "put", "patch", "delete", "head"):
                with self.subTest(url=url, method=method):
                    response = getattr(self.client, method)(url)
                    self.assertEqual(response.status_code, 405)

    def test_sales_cannot_see_discontinued_books_in_list_search_or_detail(self):
        self.client.force_login(self.sales_user)

        list_res = self.client.get(reverse("books:search"))
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(self._result_codes(list_res), ["BK-003", "BK-002", "BK-001"])
        self.assertNotContains(list_res, self.book_stopped.ten_sach)

        search_res = self.client.get(reverse("books:search"), {"q": "nguyen"})
        self.assertEqual(self._result_codes(search_res), ["BK-001"])
        self.assertNotContains(search_res, self.book_stopped.ten_sach)

        detail_res = self.client.get(
            reverse("books:detail", kwargs={"ma_sach": self.book_stopped.ma_sach})
        )
        self.assertEqual(detail_res.status_code, 403)
        self.assertNotContains(detail_res, self.book_stopped.ten_sach, status_code=403)
        self.assertNotContains(detail_res, self.book_stopped.isbn, status_code=403)

    def test_admin_superuser_inventory_and_multi_role_see_discontinued_with_badge(self):
        for user in (self.admin_user, self.super_user, self.inv_user, self.multi_user):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                list_res = self.client.get(reverse("books:search"))
                self.assertEqual(list_res.status_code, 200)
                self.assertIn("BK-004", self._result_codes(list_res))
                self.assertContains(list_res, "Ngừng kinh doanh")

                detail_res = self.client.get(
                    reverse("books:detail", kwargs={"ma_sach": self.book_stopped.ma_sach})
                )
                self.assertEqual(detail_res.status_code, 200)
                self.assertContains(detail_res, "Ngừng kinh doanh")
                self.assertContains(detail_res, self.book_stopped.ten_sach)

    def test_table_columns_formatting_stock_and_links(self):
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse("books:search"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "books/book_search.html")

        for header in (
            ">Sách</th>",
            ">Thể loại</th>",
            ">Năm XB</th>",
            ">Giá bán</th>",
            ">Tồn</th>",
            ">Trạng thái</th>",
        ):
            self.assertContains(response, header)

        html = response.content.decode("utf-8")
        self.assertLess(html.index(">Sách</th>"), html.index(">Thể loại</th>"))
        self.assertLess(html.index(">Thể loại</th>"), html.index(">Năm XB</th>"))
        self.assertLess(html.index(">Năm XB</th>"), html.index(">Giá bán</th>"))
        self.assertLess(html.index(">Giá bán</th>"), html.index(">Tồn</th>"))
        self.assertLess(html.index(">Tồn</th>"), html.index(">Trạng thái</th>"))
        self.assertContains(
            response,
            '<td role="cell" class="book-table__num book-table__year">2023</td>',
            html=False,
        )

        self.assertContains(response, "BK-001")
        self.assertContains(response, "Nguyễn Minh, Trần Ngọc Lan")
        self.assertContains(response, "Thể loại cũ, Văn học")
        self.assertContains(response, "80.000 ₫")
        self.assertContains(response, "120.000 ₫")
        self.assertContains(
            response,
            '<span class="badge badge--dot badge--danger">Hết hàng</span>',
            html=True,
        )
        self.assertTrue(
            all(row["ton_kho_display"] == "0" for row in response.context["book_rows"])
        )
        self.assertContains(
            response, reverse("books:detail", kwargs={"ma_sach": "BK-001"})
        )
        self.assertNotContains(response, "Xóa bộ lọc")
        filtered_response = self.client.get(reverse("books:search"), {"q": "BK-001"})
        self.assertContains(filtered_response, "Xóa bộ lọc")

    def test_default_list_and_search_paginate_20_per_page_desc(self):
        extra_books = [
            Sach(
                ma_sach=f"BK-{idx:03d}",
                isbn=f"9786049000{idx:03d}",
                ten_sach=f"Sách hàng loạt {idx:03d}",
                nam_xuat_ban=2025,
                gia_ban_hien_hanh=95000,
                nha_xuat_ban=self.nxb_tre,
            )
            for idx in range(5, 30)
        ]
        Sach.objects.bulk_create(extra_books)

        self.client.force_login(self.admin_user)
        default_res = self.client.get(reverse("books:search"))
        default_codes = self._result_codes(default_res)
        self.assertEqual(default_res.context["result_count"], 29)
        self.assertEqual(len(default_codes), 20)
        self.assertEqual(default_codes, [f"BK-{idx:03d}" for idx in range(29, 9, -1)])

        page2_res = self.client.get(reverse("books:search"), {"page": "2"})
        self.assertEqual(page2_res.context["result_count"], 29)
        self.assertEqual(
            self._result_codes(page2_res), [f"BK-{idx:03d}" for idx in range(9, 0, -1)]
        )

        # Blank params behave like default list.
        blank_res = self.client.get(
            reverse("books:search"),
            {"q": "   ", "the_loai": "", "gia_tu": "", "gia_den": "", "ket_hop": "AND"},
        )
        self.assertEqual(self._result_codes(blank_res), default_codes)

        # Active search condition paginates all matching books at 20 per page.
        search_p1 = self.client.get(reverse("books:search"), {"q": "hang loat"})
        self.assertEqual(search_p1.context["result_count"], 25)
        self.assertEqual(len(self._result_codes(search_p1)), 20)
        self.assertContains(
            search_p1,
            "Tìm thấy <strong>25</strong> sách phù hợp (hiển thị 1–20).",
            html=True,
        )
        search_p2 = self.client.get(
            reverse("books:search"), {"q": "hang loat", "page": "2"}
        )
        self.assertEqual(search_p2.context["result_count"], 25)
        self.assertEqual(len(self._result_codes(search_p2)), 5)
        self.assertContains(
            search_p2,
            "Tìm thấy <strong>25</strong> sách phù hợp (hiển thị 21–25).",
            html=True,
        )

    def test_search_avoids_n_plus_one_queries(self):
        self.client.force_login(self.admin_user)
        with self.assertNumQueries(8 + 3):  # session UPDATE and two savepoint queries
            # session, user, auth_group, the_loai, count, sach+nxb, tac_gia prefetch, the_loai prefetch
            response = self.client.get(reverse("books:search"))
        self.assertEqual(response.status_code, 200)

        for idx in range(10, 18):
            book = Sach.objects.create(
                ma_sach=f"NP-{idx}",
                isbn=f"9786048000{idx:03d}",
                ten_sach=f"Sách prefetch {idx}",
                nam_xuat_ban=2024,
                gia_ban_hien_hanh=70000,
                nha_xuat_ban=self.nxb_tre,
            )
            book.tac_gia.add(self.tg_minh, self.tg_lan)
            book.the_loai.add(self.tl_vh, self.tl_kn)

        with self.assertNumQueries(8 + 3):  # session UPDATE and two savepoint queries
            response = self.client.get(reverse("books:search"))
        self.assertEqual(response.status_code, 200)

    def test_keyword_search_matches_title_and_author_diacritics_insensitive(self):
        self.client.force_login(self.admin_user)
        for keyword in ("nguyen", "NGUYỄN", "Nguyễn", "nguye\u0302\u0303n"):
            with self.subTest(keyword=keyword):
                res = self.client.get(reverse("books:search"), {"q": keyword})
                self.assertEqual(self._result_codes(res), ["BK-004", "BK-001"])

        for keyword in ("dac nhan tam", "ĐẮC   NHÂN TÂM", "Đắc nhân"):
            with self.subTest(keyword=keyword):
                res = self.client.get(reverse("books:search"), {"q": keyword})
                self.assertEqual(self._result_codes(res), ["BK-002"])

    def test_category_filter_includes_all_statuses(self):
        self.client.force_login(self.admin_user)
        res = self.client.get(reverse("books:search"), {"the_loai": "TL-CU"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Thể loại cũ")
        self.assertEqual(self._result_codes(res), ["BK-001"])

        res_kn = self.client.get(reverse("books:search"), {"the_loai": "TL-KN"})
        self.assertEqual(self._result_codes(res_kn), ["BK-003", "BK-002"])

    def test_price_range_inclusive_single_bound_and_silent_swap(self):
        self.client.force_login(self.admin_user)

        inclusive = self.client.get(
            reverse("books:search"), {"gia_tu": "80000", "gia_den": "120000"}
        )
        self.assertEqual(self._result_codes(inclusive), ["BK-004", "BK-002", "BK-001"])

        only_min = self.client.get(reverse("books:search"), {"gia_tu": "120000"})
        self.assertEqual(self._result_codes(only_min), ["BK-003", "BK-002"])

        zero_min = self.client.get(reverse("books:search"), {"gia_tu": "0"})
        self.assertEqual(
            self._result_codes(zero_min), ["BK-004", "BK-003", "BK-002", "BK-001"]
        )

        only_max = self.client.get(reverse("books:search"), {"gia_den": "100000"})
        self.assertEqual(self._result_codes(only_max), ["BK-004", "BK-001"])

        swapped = self.client.get(
            reverse("books:search"), {"gia_tu": "200000", "gia_den": "100000"}
        )
        self.assertEqual(swapped.status_code, 200)
        self.assertEqual(swapped.context["form"].errors, {})
        self.assertEqual(swapped.context["form"]["gia_tu"].value(), "100000")
        self.assertEqual(swapped.context["form"]["gia_den"].value(), "200000")
        self.assertContains(swapped, 'name="gia_tu" value="100000"')
        self.assertContains(swapped, 'name="gia_den" value="200000"')
        self.assertEqual(self._result_codes(swapped), ["BK-004", "BK-002"])

    def test_and_versus_or_semantics_with_price_range_as_single_condition(self):
        self.client.force_login(self.sales_user)

        default_and = self.client.get(
            reverse("books:search"),
            {"q": "dac nhan tam", "the_loai": "TL-VH"},
        )
        self.assertEqual(self._result_codes(default_and), [])

        explicit_and = self.client.get(
            reverse("books:search"),
            {"q": "dac nhan tam", "the_loai": "TL-VH", "ket_hop": "AND"},
        )
        self.assertEqual(self._result_codes(explicit_and), [])

        explicit_or = self.client.get(
            reverse("books:search"),
            {"q": "dac nhan tam", "the_loai": "TL-VH", "ket_hop": "OR"},
        )
        self.assertEqual(self._result_codes(explicit_or), ["BK-002", "BK-001"])

        # Price range [90000, 150000] counts as ONE condition under OR.
        price_only_or = self.client.get(
            reverse("books:search"),
            {"gia_tu": "90000", "gia_den": "150000", "ket_hop": "OR"},
        )
        self.assertEqual(self._result_codes(price_only_or), ["BK-002"])

        keyword_or_price = self.client.get(
            reverse("books:search"),
            {"q": "pho nho", "gia_tu": "200000", "gia_den": "300000", "ket_hop": "OR"},
        )
        self.assertEqual(self._result_codes(keyword_or_price), ["BK-003", "BK-001"])

    def test_invalid_inputs_show_field_error_keep_values_and_skip_search(self):
        self.client.force_login(self.admin_user)

        invalid_cases = [
            ({"q": "minh", "gia_tu": "abc"}, "gia_tu"),
            ({"q": "minh", "gia_tu": "-1"}, "gia_tu"),
            ({"q": "minh", "gia_den": "-500"}, "gia_den"),
            ({"q": "minh", "the_loai": "UNKNOWN"}, "the_loai"),
            ({"q": "minh", "ket_hop": "XOR"}, "ket_hop"),
            ({"q": "a" * 256, "gia_tu": "50000"}, "q"),
        ]
        for params, error_field in invalid_cases:
            with self.subTest(params=params):
                with patch("apps.books.views.query_books") as mock_query:
                    res = self.client.get(reverse("books:search"), params)
                mock_query.assert_not_called()
                self.assertEqual(res.status_code, 200)
                self.assertFalse(res.context["show_results"])
                self.assertIn(error_field, res.context["form"].errors)
                for key, value in params.items():
                    expected = [value] if key == "the_loai" else value
                    self.assertEqual(res.context["form"][key].value(), expected)
                self.assertNotContains(res, "<table")

        # 255 characters after stripping whitespace is valid.
        valid_res = self.client.get(
            reverse("books:search"), {"q": f"   {'a' * 255}   "}
        )
        self.assertEqual(valid_res.status_code, 200)
        self.assertEqual(valid_res.context["form"].errors, {})
        self.assertTrue(valid_res.context["show_results"])

    def test_empty_scope_and_no_result_messages_are_distinct(self):
        self.client.force_login(self.sales_user)

        no_match = self.client.get(reverse("books:search"), {"q": "khong-co-sach-nay"})
        self.assertContains(no_match, "Không tìm thấy sách phù hợp.")
        self.assertNotContains(no_match, "Chưa có sách nào để hiển thị.")
        self.assertNotContains(no_match, "Không thể tải dữ liệu sách. Vui lòng thử lại.")

        TonKho.objects.exclude(sach_id=self.book_stopped.pk).delete()
        Sach.objects.exclude(pk=self.book_stopped.pk).delete()
        empty_scope = self.client.get(reverse("books:search"))
        self.assertContains(empty_scope, "Chưa có sách nào để hiển thị.")
        self.assertNotContains(empty_scope, "Không tìm thấy sách phù hợp.")

    def test_database_error_shows_load_error_message_not_no_results(self):
        self.client.force_login(self.admin_user)

        with patch(
            "apps.books.views.query_books", side_effect=DatabaseError("db down")
        ):
            res = self.client.get(reverse("books:search"), {"q": "minh"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Không thể tải dữ liệu sách. Vui lòng thử lại.")
        self.assertNotContains(res, "Không tìm thấy sách phù hợp.")
        self.assertNotContains(res, "Chưa có sách nào để hiển thị.")

        with patch(
            "apps.books.views.get_category_choices",
            side_effect=DatabaseError("db down"),
        ):
            cat_res = self.client.get(
                reverse("books:search"), {"q": "minh", "the_loai": "TL-VH"}
            )
        self.assertEqual(cat_res.status_code, 200)
        self.assertContains(cat_res, "Không thể tải dữ liệu sách. Vui lòng thử lại.")
        self.assertEqual(cat_res.context["form"]["q"].value(), "minh")
        self.assertEqual(cat_res.context["form"].errors, {})

    def test_detail_page_shows_all_fields_preserves_back_query_and_handles_404(self):
        self.client.force_login(self.admin_user)
        search_res = self.client.get(
            reverse("books:search"), {"q": "pho nho", "ket_hop": "OR"}
        )
        detail_url = search_res.context["book_rows"][0]["detail_url"]
        self.assertTrue(detail_url.startswith("/books/BK-001/?"))

        detail_res = self.client.get(f"{detail_url}&ignored=1")
        self.assertEqual(detail_res.status_code, 200)
        self.assertTemplateUsed(detail_res, "books/book_detail.html")
        for expected in (
            "BK-001",
            "9786041000001",
            "Chuyện phố nhỏ",
            "Nguyễn Minh, Trần Ngọc Lan",
            "Thể loại cũ, Văn học",
            "NXB Trẻ",
            "2023",
            "80.000 ₫",
            '<dd class="book-detail-list__value">0</dd>',
            "Đang kinh doanh",
            "Tập truyện ngắn về Hà Nội.",
            "Quay lại",
        ):
            self.assertContains(detail_res, expected)
        self.assertEqual(
            detail_res.context["back_url"], "/books/?q=pho+nho&ket_hop=OR"
        )
        self.assertNotIn("ignored=", detail_res.context["back_url"])

        # Read-only detail view contains no forms inside <main>.
        html = detail_res.content.decode("utf-8")
        main_section = html.split("<main", 1)[1].split("</main>", 1)[0]
        self.assertNotIn("<form", main_section)

        # Blank description displays fallback text.
        blank_desc = self.client.get(
            reverse("books:detail", kwargs={"ma_sach": "BK-002"})
        )
        self.assertContains(blank_desc, "Chưa có mô tả.")
        self.assertEqual(blank_desc.context["back_url"], "/books/")

        # Unknown book code returns 404 with Vietnamese message.
        missing = self.client.get(
            reverse("books:detail", kwargs={"ma_sach": "KHONG-TON-TAI"})
        )
        self.assertEqual(missing.status_code, 404)
        self.assertContains(missing, "Không tìm thấy sách", status_code=404)

    def test_detail_database_error_displays_load_error(self):
        self.client.force_login(self.admin_user)
        with patch(
            "apps.books.views.get_books_base_queryset",
            side_effect=DatabaseError("db down"),
        ):
            res = self.client.get(
                reverse("books:detail", kwargs={"ma_sach": "BK-001"})
            )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Không thể tải dữ liệu sách. Vui lòng thử lại.")

    def test_sidebar_menu_points_to_books_url_and_marks_active(self):
        self.client.force_login(self.sales_user)
        for url in (
            reverse("books:search"),
            reverse("books:detail", kwargs={"ma_sach": "BK-001"}),
        ):
            with self.subTest(url=url):
                res = self.client.get(url)
                self.assertEqual(res.status_code, 200)
                book_items = [
                    item
                    for section in res.context["nav_sections"]
                    for item in section["items"]
                    if item["slug"] == "book-search"
                ]
                self.assertEqual(len(book_items), 1)
                self.assertEqual(book_items[0]["url"], "/books/")
                self.assertTrue(book_items[0]["is_active"])
                self.assertFalse(book_items[0]["is_placeholder"])
                self.assertContains(res, 'aria-current="page"', count=1)

    def test_book_codes_with_slashes_and_url_unsafe_chars_round_trip(self):
        special_books = [
            ("VH/2024/01", "9786047000001", "Sách mã có dấu gạch chéo"),
            ("BK 2024 01", "9786047000002", "Sách mã có khoảng trắng"),
            ("BK?2024", "9786047000003", "Sách mã có dấu hỏi"),
            ("BK#2024", "9786047000004", "Sách mã có dấu thăng"),
            ("BK%2024", "9786047000005", "Sách mã có dấu phần trăm"),
        ]
        for code, isbn, title in special_books:
            Sach.objects.create(
                ma_sach=code,
                isbn=isbn,
                ten_sach=title,
                nam_xuat_ban=2024,
                gia_ban_hien_hanh=90000,
                nha_xuat_ban=self.nxb_tre,
            )

        self.client.force_login(self.admin_user)
        list_res = self.client.get(reverse("books:search"))
        self.assertEqual(list_res.status_code, 200)
        self.assertTemplateUsed(list_res, "books/book_search.html")

        rows_by_code = {row["ma_sach"]: row for row in list_res.context["book_rows"]}
        for code, _isbn, title in special_books:
            with self.subTest(ma_sach=code):
                self.assertIn(code, rows_by_code)
                detail_url = rows_by_code[code]["detail_url"]
                self.assertContains(list_res, f'href="{detail_url}"')
                detail_res = self.client.get(detail_url)
                self.assertEqual(detail_res.status_code, 200)
                self.assertTemplateUsed(detail_res, "books/book_detail.html")
                self.assertContains(detail_res, title)
                self.assertEqual(detail_res.context["book"]["ma_sach"], code)

        for unknown_code in ("KHONG-TON-TAI", "VH/2024/99"):
            with self.subTest(unknown_code=unknown_code):
                missing_res = self.client.get(
                    reverse("books:detail", kwargs={"ma_sach": unknown_code})
                )
                self.assertEqual(missing_res.status_code, 404)
                self.assertContains(missing_res, "Không tìm thấy sách", status_code=404)

    def test_sort_select_renders_all_options_and_keeps_selection(self):
        self.client.force_login(self.admin_user)
        initial_res = self.client.get(reverse("books:search"))
        self.assertEqual(initial_res.status_code, 200)
        self.assertContains(initial_res, 'name="sap_xep"')
        for value, label in SORT_CHOICES:
            with self.subTest(value=value):
                self.assertContains(initial_res, label)
                res = self.client.get(reverse("books:search"), {"sap_xep": value})
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, f'<option value="{value}" selected>{label}</option>')

    def test_sort_options_order_vietnamese_titles_and_tie_breaks(self):
        extra = [
            ("BK-005", "9786041000005", "Dế Mèn phiêu lưu ký", 2024, 120000),
            ("BK-006", "9786041000006", "Em bé thông minh", 2021, 80000),
            ("BK-007", "9786041000007", "Zebra Tales", 2025, 250000),
            ("BK-008", "9786041000008", "ánh", 2022, 100000),
            ("BK-009", "9786041000009", "anh", 2022, 100000),
        ]
        for code, isbn, title, year, price in extra:
            Sach.objects.create(
                ma_sach=code,
                isbn=isbn,
                ten_sach=title,
                nam_xuat_ban=year,
                gia_ban_hien_hanh=price,
                nha_xuat_ban=self.nxb_tre,
            )

        expected_orders = {
            "": ["BK-009", "BK-008", "BK-007", "BK-006", "BK-005", "BK-004", "BK-003", "BK-002", "BK-001"],
            "ma_asc": ["BK-001", "BK-002", "BK-003", "BK-004", "BK-005", "BK-006", "BK-007", "BK-008", "BK-009"],
            "ten_asc": ["BK-004", "BK-008", "BK-009", "BK-003", "BK-001", "BK-002", "BK-005", "BK-006", "BK-007"],
            "ten_desc": ["BK-007", "BK-006", "BK-005", "BK-002", "BK-001", "BK-003", "BK-008", "BK-009", "BK-004"],
            "gia_asc": ["BK-001", "BK-006", "BK-004", "BK-008", "BK-009", "BK-002", "BK-005", "BK-003", "BK-007"],
            "gia_desc": ["BK-003", "BK-007", "BK-002", "BK-005", "BK-004", "BK-008", "BK-009", "BK-001", "BK-006"],
            "nam_desc": ["BK-003", "BK-007", "BK-002", "BK-005", "BK-001", "BK-008", "BK-009", "BK-006", "BK-004"],
            "nam_asc": ["BK-004", "BK-006", "BK-008", "BK-009", "BK-001", "BK-002", "BK-005", "BK-003", "BK-007"],
        }

        self.client.force_login(self.admin_user)
        for sort_value, expected in expected_orders.items():
            with self.subTest(sap_xep=sort_value):
                params = {"sap_xep": sort_value} if sort_value else {}
                res = self.client.get(reverse("books:search"), params)
                self.assertEqual(res.status_code, 200)
                self.assertEqual(self._result_codes(res), expected)

        explicit_empty = self.client.get(reverse("books:search"), {"sap_xep": ""})
        self.assertEqual(self._result_codes(explicit_empty), expected_orders[""])

    def test_unfiltered_sort_applies_before_pagination(self):
        TonKho.objects.all().delete()
        Sach.objects.all().delete()
        bulk_books = [
            Sach(
                ma_sach=f"BK-{idx:03d}",
                isbn=f"9786046000{idx:03d}",
                ten_sach=f"Mục tiêu {idx:03d}",
                nam_xuat_ban=2000 + idx,
                gia_ban_hien_hanh=50000 + idx * 1000,
                nha_xuat_ban=self.nxb_tre,
            )
            for idx in range(1, 26)
        ]
        # Discontinued lowest-price book verifies role scoping happens before sorting and slicing.
        bulk_books.append(
            Sach(
                ma_sach="BK-000",
                isbn="9786046000000",
                ten_sach="Ánh dương ngừng bán",
                nam_xuat_ban=1990,
                gia_ban_hien_hanh=10000,
                trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                nha_xuat_ban=self.nxb_tre,
            )
        )
        Sach.objects.bulk_create(bulk_books)

        self.client.force_login(self.admin_user)
        default_res = self.client.get(reverse("books:search"))
        self.assertEqual(default_res.context["result_count"], 26)
        self.assertEqual(
            self._result_codes(default_res),
            [f"BK-{idx:03d}" for idx in range(25, 5, -1)],
        )

        for sort_value in ("ma_asc", "gia_asc", "nam_asc", "ten_asc"):
            with self.subTest(role="admin", sap_xep=sort_value):
                res_p1 = self.client.get(reverse("books:search"), {"sap_xep": sort_value})
                self.assertEqual(res_p1.context["result_count"], 26)
                self.assertEqual(
                    self._result_codes(res_p1),
                    [f"BK-{idx:03d}" for idx in range(0, 20)],
                )
                res_p2 = self.client.get(
                    reverse("books:search"), {"sap_xep": sort_value, "page": "2"}
                )
                self.assertEqual(
                    self._result_codes(res_p2),
                    [f"BK-{idx:03d}" for idx in range(20, 26)],
                )

        title_desc_p1 = self.client.get(reverse("books:search"), {"sap_xep": "ten_desc"})
        self.assertEqual(
            self._result_codes(title_desc_p1),
            [f"BK-{idx:03d}" for idx in range(25, 5, -1)],
        )
        title_desc_p2 = self.client.get(
            reverse("books:search"), {"sap_xep": "ten_desc", "page": "2"}
        )
        self.assertEqual(
            self._result_codes(title_desc_p2),
            [f"BK-{idx:03d}" for idx in range(5, -1, -1)],
        )

        self.client.force_login(self.sales_user)
        sales_cheap = self.client.get(reverse("books:search"), {"sap_xep": "gia_asc"})
        self.assertEqual(sales_cheap.context["result_count"], 25)
        self.assertEqual(
            self._result_codes(sales_cheap),
            [f"BK-{idx:03d}" for idx in range(1, 21)],
        )
        self.assertNotIn("BK-000", self._result_codes(sales_cheap))
        sales_cheap_p2 = self.client.get(
            reverse("books:search"), {"sap_xep": "gia_asc", "page": "2"}
        )
        self.assertEqual(
            self._result_codes(sales_cheap_p2),
            [f"BK-{idx:03d}" for idx in range(21, 26)],
        )

    def test_sort_only_keeps_unfiltered_state_and_updates_heading(self):
        self.client.force_login(self.admin_user)
        default_res = self.client.get(reverse("books:search"))
        self.assertFalse(default_res.context["is_search"])
        self.assertContains(
            default_res,
            "Hiển thị <strong>1–4</strong> trong tổng số <strong>4</strong> sách, mới nhất trước.",
            html=True,
        )
        self.assertNotContains(default_res, "tối đa 20 sách")

        for value, label in SORT_CHOICES:
            if not value:
                continue
            with self.subTest(sap_xep=value):
                res = self.client.get(reverse("books:search"), {"sap_xep": value})
                self.assertFalse(res.context["is_search"])
                self.assertNotContains(res, "mới nhất")
                self.assertNotContains(res, "tối đa 20 sách")
                self.assertContains(
                    res,
                    f"Hiển thị <strong>1–4</strong> trong tổng số <strong>4</strong> sách theo thứ tự: {label}.",
                    html=True,
                )

        TonKho.objects.all().delete()
        Sach.objects.all().delete()
        empty_sorted = self.client.get(reverse("books:search"), {"sap_xep": "gia_asc"})
        self.assertFalse(empty_sorted.context["is_search"])
        self.assertContains(empty_sorted, "Chưa có sách nào để hiển thị.")
        self.assertNotContains(empty_sorted, "Không tìm thấy sách phù hợp.")

    def test_sort_combined_with_filters_returns_all_matches_in_order(self):
        self.client.force_login(self.admin_user)
        filtered = self.client.get(
            reverse("books:search"),
            {"the_loai": "TL-KN", "sap_xep": "gia_asc"},
        )
        self.assertTrue(filtered.context["is_search"])
        self.assertEqual(self._result_codes(filtered), ["BK-002", "BK-003"])

        or_filtered = self.client.get(
            reverse("books:search"),
            {"q": "dac nhan tam", "the_loai": "TL-VH", "ket_hop": "OR", "sap_xep": "ten_asc"},
        )
        self.assertEqual(self._result_codes(or_filtered), ["BK-004", "BK-001", "BK-002"])

        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"FLT-{idx:03d}",
                    isbn=f"9786045000{idx:03d}",
                    ten_sach=f"Tuyển tập {idx:03d}",
                    nam_xuat_ban=2024,
                    gia_ban_hien_hanh=300000 - idx * 1000,
                    nha_xuat_ban=self.nxb_tre,
                )
                for idx in range(1, 24)
            ]
        )
        page1 = self.client.get(
            reverse("books:search"),
            {"q": "tuyen tap", "sap_xep": "gia_asc"},
        )
        self.assertEqual(page1.context["result_count"], 23)
        self.assertEqual(
            self._result_codes(page1),
            [f"FLT-{idx:03d}" for idx in range(23, 3, -1)],
        )
        page2 = self.client.get(
            reverse("books:search"),
            {"q": "tuyen tap", "sap_xep": "gia_asc", "page": "2"},
        )
        self.assertEqual(page2.context["result_count"], 23)
        self.assertEqual(
            self._result_codes(page2),
            [f"FLT-{idx:03d}" for idx in range(3, 0, -1)],
        )

    def test_filtered_search_applies_every_sort_option_with_tie_breaks(self):
        extra = [
            ("BK-005", "9786041000005", "Dế Mèn phiêu lưu ký", 2024, 120000),
            ("BK-006", "9786041000006", "Zebra guide", 2025, 250000),
            ("BK-007", "9786041000007", "ánh sáng", 2021, 90000),
            ("BK-008", "9786041000008", "anh sáng", 2021, 90000),
            ("BK-009", "9786041000009", "Bình minh", 2026, 70000),
        ]
        for code, isbn, title, year, price in extra:
            book = Sach.objects.create(
                ma_sach=code,
                isbn=isbn,
                ten_sach=title,
                nam_xuat_ban=year,
                gia_ban_hien_hanh=price,
                nha_xuat_ban=self.nxb_tre,
            )
            book.the_loai.add(self.tl_kn)

        expected_orders = {
            "": ["BK-009", "BK-008", "BK-007", "BK-006", "BK-005", "BK-003", "BK-002"],
            "ma_asc": ["BK-002", "BK-003", "BK-005", "BK-006", "BK-007", "BK-008", "BK-009"],
            "ten_asc": ["BK-007", "BK-008", "BK-009", "BK-003", "BK-002", "BK-005", "BK-006"],
            "ten_desc": ["BK-006", "BK-005", "BK-002", "BK-003", "BK-009", "BK-007", "BK-008"],
            "gia_asc": ["BK-009", "BK-007", "BK-008", "BK-002", "BK-005", "BK-003", "BK-006"],
            "gia_desc": ["BK-003", "BK-006", "BK-002", "BK-005", "BK-007", "BK-008", "BK-009"],
            "nam_desc": ["BK-009", "BK-003", "BK-006", "BK-002", "BK-005", "BK-007", "BK-008"],
            "nam_asc": ["BK-007", "BK-008", "BK-002", "BK-005", "BK-003", "BK-006", "BK-009"],
        }
        self.assertEqual(set(expected_orders), {value for value, _ in SORT_CHOICES})

        self.client.force_login(self.admin_user)
        for sort_value, expected in expected_orders.items():
            with self.subTest(sap_xep=sort_value):
                params = {"the_loai": "TL-KN"}
                if sort_value:
                    params["sap_xep"] = sort_value
                res = self.client.get(reverse("books:search"), params)
                self.assertEqual(res.status_code, 200)
                self.assertTrue(res.context["is_search"])
                self.assertEqual(self._result_codes(res), expected)

        explicit_empty = self.client.get(
            reverse("books:search"),
            {"the_loai": "TL-KN", "sap_xep": ""},
        )
        self.assertTrue(explicit_empty.context["is_search"])
        self.assertEqual(self._result_codes(explicit_empty), expected_orders[""])

    def test_invalid_sort_falls_back_to_default_order(self):
        self.client.force_login(self.admin_user)
        unfiltered = self.client.get(reverse("books:search"), {"sap_xep": "abc"})
        self.assertEqual(unfiltered.status_code, 200)
        self.assertTrue(unfiltered.context["show_results"])
        self.assertFalse(unfiltered.context["is_search"])
        self.assertEqual(self._result_codes(unfiltered), ["BK-004", "BK-003", "BK-002", "BK-001"])
        self.assertContains(
            unfiltered,
            "Hiển thị <strong>1–4</strong> trong tổng số <strong>4</strong> sách, mới nhất trước.",
            html=True,
        )
        self.assertContains(unfiltered, '<option value="" selected>Mới thêm gần nhất</option>')
        self.assertNotIn("sap_xep=", unfiltered.context["book_rows"][0]["detail_url"])

        filtered = self.client.get(
            reverse("books:search"),
            {"q": "nguyen", "sap_xep": "abc"},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertTrue(filtered.context["show_results"])
        self.assertEqual(self._result_codes(filtered), ["BK-004", "BK-001"])
        self.assertNotIn("sap_xep=", filtered.context["book_rows"][0]["detail_url"])

        # Valid sort stays selected when another filter fails validation.
        invalid_filter = self.client.get(
            reverse("books:search"),
            {"gia_tu": "abc", "sap_xep": "gia_desc"},
        )
        self.assertFalse(invalid_filter.context["show_results"])
        self.assertEqual(invalid_filter.context["form"]["sap_xep"].value(), "gia_desc")

        # Direct search helper also falls back safely.
        direct_codes = [
            book.ma_sach
            for book in query_books({ADMIN}, BookSearchCriteria(sap_xep="invalid"))
        ]
        self.assertEqual(direct_codes, ["BK-004", "BK-003", "BK-002", "BK-001"])

    def test_detail_back_link_preserves_sort_alone_and_with_filters(self):
        self.client.force_login(self.admin_user)

        sort_only_res = self.client.get(reverse("books:search"), {"sap_xep": "gia_asc"})
        sort_only_detail_url = sort_only_res.context["book_rows"][0]["detail_url"]
        self.assertEqual(
            parse_qs(urlparse(sort_only_detail_url).query).get("sap_xep"),
            ["gia_asc"],
        )
        sort_only_detail = self.client.get(sort_only_detail_url)
        back_url = sort_only_detail.context["back_url"]
        self.assertTrue(back_url.startswith("/books/?"))
        self.assertEqual(parse_qs(urlparse(back_url).query).get("sap_xep"), ["gia_asc"])
        returned = self.client.get(back_url)
        self.assertEqual(self._result_codes(returned), ["BK-001", "BK-004", "BK-002", "BK-003"])
        self.assertEqual(returned.context["form"]["sap_xep"].value(), "gia_asc")

        combined_res = self.client.get(
            reverse("books:search"),
            {"q": "pho nho", "ket_hop": "OR", "sap_xep": "ten_desc"},
        )
        combined_detail_url = combined_res.context["book_rows"][0]["detail_url"]
        combined_detail = self.client.get(f"{combined_detail_url}&ignored=1")
        self.assertEqual(
            combined_detail.context["back_url"],
            "/books/?q=pho+nho&ket_hop=OR&sap_xep=ten_desc",
        )

    def test_sales_visibility_excludes_discontinued_under_every_sort(self):
        self.client.force_login(self.sales_user)
        for sort_value, _label in SORT_CHOICES:
            with self.subTest(role="sales", sap_xep=sort_value):
                params = {"sap_xep": sort_value} if sort_value else {}
                res = self.client.get(reverse("books:search"), params)
                self.assertEqual(res.status_code, 200)
                codes = self._result_codes(res)
                self.assertNotIn("BK-004", codes)
                self.assertEqual(set(codes), {"BK-001", "BK-002", "BK-003"})

        self.client.force_login(self.admin_user)
        for sort_value, _label in SORT_CHOICES:
            with self.subTest(role="admin", sap_xep=sort_value):
                params = {"sap_xep": sort_value} if sort_value else {}
                res = self.client.get(reverse("books:search"), params)
                self.assertIn("BK-004", self._result_codes(res))

    def test_title_sort_avoids_n_plus_one_queries(self):
        self.client.force_login(self.admin_user)
        with self.assertNumQueries(7 + 3):  # session UPDATE and two savepoint queries
            res = self.client.get(reverse("books:search"), {"sap_xep": "ten_asc"})
        self.assertEqual(res.status_code, 200)

    def test_manage_list_ignores_sort_parameter_and_omits_sort_control(self):
        self.client.force_login(self.admin_user)
        expected_default = ["BK-004", "BK-003", "BK-002", "BK-001"]

        for params in (
            {},
            {"sap_xep": "gia_asc"},
            {"sap_xep": "ten_asc"},
            {"sap_xep": "abc"},
        ):
            with self.subTest(params=params):
                res = self.client.get(reverse("books:manage_list"), params)
                self.assertEqual(res.status_code, 200)
                self.assertNotContains(res, 'name="sap_xep"')
                self.assertNotIn("sap_xep", res.context["form"].fields)
                self.assertEqual(res.context["form"].errors, {})
                self.assertEqual(self._result_codes(res), expected_default)
                self.assertNotIn("sap_xep=", res.context["book_rows"][0]["detail_url"])

        filtered = self.client.get(
            reverse("books:manage_list"),
            {"the_loai": "TL-KN", "sap_xep": "gia_asc"},
        )
        self.assertEqual(self._result_codes(filtered), ["BK-003", "BK-002"])
        self.assertNotIn("sap_xep=", filtered.context["book_rows"][0]["detail_url"])

        detail_from_manage = self.client.get(
            reverse("books:detail", kwargs={"ma_sach": "BK-001"}),
            {"source": "manage", "the_loai": "TL-KN", "sap_xep": "gia_asc", "page": "2"},
        )
        self.assertEqual(
            detail_from_manage.context["back_url"],
            "/books/manage/?the_loai=TL-KN&page=2",
        )

    def test_status_filter_visibility_and_position_by_role(self):
        for user in (self.admin_user, self.super_user, self.inv_user, self.multi_user):
            self.client.force_login(user)
            for url_name in ("books:search", "books:manage_list"):
                with self.subTest(user=user.username, url_name=url_name):
                    res = self.client.get(reverse(url_name))
                    self.assertEqual(res.status_code, 200)
                    self.assertIn("trang_thai", res.context["form"].fields)
                    html = res.content.decode("utf-8")
                    self.assertIn('name="trang_thai"', html)
                    self.assertLess(
                        html.index('name="trang_thai"'),
                        html.index('name="ket_hop"'),
                    )
                    for value, label in STATUS_FILTER_CHOICES:
                        self.assertIn(f'value="{value}"', html)
                        self.assertIn(label, html)

        self.client.force_login(self.sales_user)
        sales_res = self.client.get(reverse("books:search"))
        self.assertEqual(sales_res.status_code, 200)
        self.assertNotIn("trang_thai", sales_res.context["form"].fields)
        self.assertNotContains(sales_res, 'name="trang_thai"')

    def test_status_filter_values_on_search_and_manage_list(self):
        cases = (
            ("", ["BK-004", "BK-003", "BK-002", "BK-001"], False, "Tất cả"),
            (
                TrangThaiKinhDoanh.DANG_KINH_DOANH,
                ["BK-003", "BK-002", "BK-001"],
                True,
                "Đang kinh doanh",
            ),
            (
                TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                ["BK-004"],
                True,
                "Ngừng kinh doanh",
            ),
        )
        for user in (self.admin_user, self.inv_user):
            self.client.force_login(user)
            for url_name in ("books:search", "books:manage_list"):
                for status_value, expected_codes, expected_is_search, label in cases:
                    with self.subTest(
                        user=user.username, url_name=url_name, trang_thai=status_value
                    ):
                        res = self.client.get(
                            reverse(url_name), {"trang_thai": status_value}
                        )
                        self.assertEqual(res.status_code, 200)
                        self.assertEqual(res.context["is_search"], expected_is_search)
                        self.assertEqual(self._result_codes(res), expected_codes)
                        widget = self._parse_multiselect(res, "trang_thai")
                        expected_checked = {status_value} if status_value else set()
                        self.assertEqual(widget["checked"], expected_checked)
                        self.assertEqual(widget["summary"], label)
                        if expected_is_search:
                            self.assertContains(
                                res,
                                f"Tìm thấy <strong>{len(expected_codes)}</strong> sách phù hợp",
                            )

    def test_status_filter_always_applied_as_and_under_or_mode(self):
        stopped_kn = Sach.objects.create(
            ma_sach="BK-005",
            isbn="9786041000005",
            ten_sach="Kỹ năng ngừng bán",
            nam_xuat_ban=2021,
            gia_ban_hien_hanh=95000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            nha_xuat_ban=self.nxb_tre,
        )
        stopped_kn.tac_gia.add(self.tg_carnegie)
        stopped_kn.the_loai.add(self.tl_kn)

        stopped_other = Sach.objects.create(
            ma_sach="BK-006",
            isbn="9786041000006",
            ten_sach="Tác phẩm không khớp",
            nam_xuat_ban=2019,
            gia_ban_hien_hanh=70000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            nha_xuat_ban=self.nxb_kd,
        )
        stopped_other.tac_gia.add(self.tg_lan)
        stopped_other.the_loai.add(self.tl_cu)

        self.client.force_login(self.admin_user)
        for url_name in ("books:search", "books:manage_list"):
            with self.subTest(url_name=url_name, mode="discontinued_or"):
                res = self.client.get(
                    reverse(url_name),
                    {
                        "q": "nguyen",
                        "the_loai": "TL-KN",
                        "ket_hop": "OR",
                        "trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                    },
                )
                self.assertEqual(self._result_codes(res), ["BK-005", "BK-004"])

            with self.subTest(url_name=url_name, mode="active_or"):
                res = self.client.get(
                    reverse(url_name),
                    {
                        "q": "nguyen",
                        "the_loai": "TL-KN",
                        "ket_hop": "OR",
                        "trang_thai": TrangThaiKinhDoanh.DANG_KINH_DOANH,
                    },
                )
                self.assertEqual(self._result_codes(res), ["BK-003", "BK-002", "BK-001"])

            with self.subTest(url_name=url_name, mode="discontinued_and"):
                res = self.client.get(
                    reverse(url_name),
                    {
                        "q": "nguyen",
                        "the_loai": "TL-VH",
                        "ket_hop": "AND",
                        "trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                    },
                )
                self.assertEqual(self._result_codes(res), ["BK-004"])

    def test_status_only_search_is_not_capped_at_20(self):
        extra = [
            Sach(
                ma_sach=f"ACT-{idx:03d}",
                isbn=f"9786043100{idx:03d}",
                ten_sach=f"Sách đang bán {idx:03d}",
                nam_xuat_ban=2024,
                gia_ban_hien_hanh=90000,
                trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
                nha_xuat_ban=self.nxb_tre,
            )
            for idx in range(1, 23)
        ] + [
            Sach(
                ma_sach=f"STP-{idx:03d}",
                isbn=f"9786043200{idx:03d}",
                ten_sach=f"Sách ngừng bán {idx:03d}",
                nam_xuat_ban=2020,
                gia_ban_hien_hanh=90000,
                trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                nha_xuat_ban=self.nxb_kd,
            )
            for idx in range(1, 23)
        ]
        Sach.objects.bulk_create(extra)

        self.client.force_login(self.admin_user)
        active_res = self.client.get(
            reverse("books:search"),
            {"trang_thai": TrangThaiKinhDoanh.DANG_KINH_DOANH},
        )
        self.assertTrue(active_res.context["is_search"])
        self.assertEqual(active_res.context["result_count"], 25)
        self.assertEqual(len(self._result_codes(active_res)), 20)
        self.assertContains(
            active_res,
            "Tìm thấy <strong>25</strong> sách phù hợp (hiển thị 1–20).",
            html=True,
        )
        active_p2 = self.client.get(
            reverse("books:search"),
            {"trang_thai": TrangThaiKinhDoanh.DANG_KINH_DOANH, "page": "2"},
        )
        self.assertEqual(len(self._result_codes(active_p2)), 5)
        self.assertContains(
            active_p2,
            "Tìm thấy <strong>25</strong> sách phù hợp (hiển thị 21–25).",
            html=True,
        )

        stopped_res = self.client.get(
            reverse("books:search"),
            {"trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH},
        )
        self.assertTrue(stopped_res.context["is_search"])
        self.assertEqual(stopped_res.context["result_count"], 23)
        self.assertEqual(len(self._result_codes(stopped_res)), 20)
        self.assertContains(
            stopped_res,
            "Tìm thấy <strong>23</strong> sách phù hợp (hiển thị 1–20).",
            html=True,
        )
        stopped_p2 = self.client.get(
            reverse("books:search"),
            {"trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH, "page": "2"},
        )
        self.assertEqual(len(self._result_codes(stopped_p2)), 3)
        self.assertContains(
            stopped_p2,
            "Tìm thấy <strong>23</strong> sách phù hợp (hiển thị 21–23).",
            html=True,
        )

    def test_sales_ignores_status_parameter(self):
        self.client.force_login(self.sales_user)
        for status_value in (
            TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            TrangThaiKinhDoanh.DANG_KINH_DOANH,
            "abc",
        ):
            with self.subTest(trang_thai=status_value):
                res = self.client.get(
                    reverse("books:search"), {"trang_thai": status_value}
                )
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.context["form"].errors, {})
                self.assertTrue(res.context["show_results"])
                self.assertFalse(res.context["is_search"])
                self.assertEqual(self._result_codes(res), ["BK-003", "BK-002", "BK-001"])
                self.assertNotIn("trang_thai=", res.context["book_rows"][0]["detail_url"])

        filtered = self.client.get(
            reverse("books:search"),
            {"q": "nguyen", "trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.context["form"].errors, {})
        self.assertEqual(self._result_codes(filtered), ["BK-001"])
        self.assertNotIn("trang_thai=", filtered.context["book_rows"][0]["detail_url"])

        detail_res = self.client.get(
            reverse("books:detail", kwargs={"ma_sach": "BK-001"}),
            {"q": "nguyen", "trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH},
        )
        self.assertNotIn("trang_thai=", detail_res.context["back_url"])

        direct_codes = [
            book.ma_sach
            for book in query_books(
                {SALES},
                BookSearchCriteria(trang_thai=(TrangThaiKinhDoanh.NGUNG_KINH_DOANH,)),
            )
        ]
        self.assertEqual(direct_codes, ["BK-003", "BK-002", "BK-001"])

    def test_invalid_status_shows_field_error_without_500(self):
        self.client.force_login(self.admin_user)
        for url_name in ("books:search", "books:manage_list"):
            with self.subTest(url_name=url_name):
                with patch("apps.books.views.query_books") as mock_query:
                    res = self.client.get(reverse(url_name), {"trang_thai": "abc"})
                mock_query.assert_not_called()
                self.assertEqual(res.status_code, 200)
                self.assertFalse(res.context["show_results"])
                self.assertIn("trang_thai", res.context["form"].errors)
                self.assertEqual(res.context["form"]["trang_thai"].value(), ["abc"])

    def test_status_filter_preserved_in_back_and_pagination_links(self):
        self.client.force_login(self.admin_user)
        search_res = self.client.get(
            reverse("books:search"),
            {
                "trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                "sap_xep": "gia_asc",
            },
        )
        detail_url = search_res.context["book_rows"][0]["detail_url"]
        detail_query = parse_qs(urlparse(detail_url).query)
        self.assertEqual(
            detail_query.get("trang_thai"), [TrangThaiKinhDoanh.NGUNG_KINH_DOANH]
        )
        self.assertEqual(detail_query.get("sap_xep"), ["gia_asc"])

        detail_res = self.client.get(detail_url)
        back_query = parse_qs(urlparse(detail_res.context["back_url"]).query)
        self.assertTrue(detail_res.context["back_url"].startswith("/books/?"))
        self.assertEqual(
            back_query.get("trang_thai"), [TrangThaiKinhDoanh.NGUNG_KINH_DOANH]
        )
        self.assertEqual(back_query.get("sap_xep"), ["gia_asc"])

        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"PG-{idx:03d}",
                    isbn=f"9786043300{idx:03d}",
                    ten_sach=f"Sách phân trang {idx:03d}",
                    nam_xuat_ban=2024,
                    gia_ban_hien_hanh=85000,
                    trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
                    nha_xuat_ban=self.nxb_tre,
                )
                for idx in range(1, 20)
            ]
        )
        page1 = self.client.get(
            reverse("books:manage_list"),
            {"trang_thai": TrangThaiKinhDoanh.DANG_KINH_DOANH},
        )
        next_url = page1.context["next_page_url"]
        next_query = parse_qs(urlparse(next_url).query)
        self.assertEqual(
            next_query.get("trang_thai"), [TrangThaiKinhDoanh.DANG_KINH_DOANH]
        )
        self.assertEqual(next_query.get("page"), ["2"])

        page2 = self.client.get(next_url)
        self.assertEqual(len(self._result_codes(page2)), 2)
        prev_query = parse_qs(urlparse(page2.context["prev_page_url"]).query)
        self.assertEqual(
            prev_query.get("trang_thai"), [TrangThaiKinhDoanh.DANG_KINH_DOANH]
        )
        self.assertEqual(prev_query.get("page"), ["1"])

        manage_detail_url = page2.context["book_rows"][0]["detail_url"]
        manage_detail_res = self.client.get(f"{manage_detail_url}&sap_xep=gia_asc")
        manage_back_url = manage_detail_res.context["back_url"]
        self.assertTrue(manage_back_url.startswith("/books/manage/?"))
        manage_back_query = parse_qs(urlparse(manage_back_url).query)
        self.assertEqual(
            manage_back_query.get("trang_thai"), [TrangThaiKinhDoanh.DANG_KINH_DOANH]
        )
        self.assertEqual(manage_back_query.get("page"), ["2"])
        self.assertNotIn("sap_xep", manage_back_query)

    def test_status_filter_combines_with_sort_on_search_page(self):
        Sach.objects.create(
            ma_sach="BK-005",
            isbn="9786041000005",
            ten_sach="Bản lưu trữ",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=60000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            nha_xuat_ban=self.nxb_tre,
        )
        self.client.force_login(self.admin_user)
        cases = (
            (TrangThaiKinhDoanh.DANG_KINH_DOANH, "gia_asc", ["BK-001", "BK-002", "BK-003"]),
            (TrangThaiKinhDoanh.DANG_KINH_DOANH, "ten_asc", ["BK-003", "BK-001", "BK-002"]),
            (TrangThaiKinhDoanh.DANG_KINH_DOANH, "nam_desc", ["BK-003", "BK-002", "BK-001"]),
            (TrangThaiKinhDoanh.NGUNG_KINH_DOANH, "gia_asc", ["BK-005", "BK-004"]),
            (TrangThaiKinhDoanh.NGUNG_KINH_DOANH, "ten_desc", ["BK-005", "BK-004"]),
            (TrangThaiKinhDoanh.NGUNG_KINH_DOANH, "nam_asc", ["BK-004", "BK-005"]),
        )
        for status_value, sort_value, expected_codes in cases:
            with self.subTest(trang_thai=status_value, sap_xep=sort_value):
                res = self.client.get(
                    reverse("books:search"),
                    {"trang_thai": status_value, "sap_xep": sort_value},
                )
                self.assertEqual(res.status_code, 200)
                self.assertEqual(self._result_codes(res), expected_codes)

        with self.assertNumQueries(7 + 3):  # session UPDATE and two savepoint queries
            self.client.get(
                reverse("books:search"),
                {
                    "trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                    "sap_xep": "ten_asc",
                },
            )

    def _parse_multiselect(self, response, field_name: str) -> dict:
        trigger_id = f"id_{field_name}_trigger"
        summary_id = f"id_{field_name}_summary"
        label_id = f"id_{field_name}_label"

        class _Parser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.checkboxes: dict[str, bool] = {}
                self.trigger_attrs: dict[str, str] = {}
                self.group_attrs: dict[str, str] = {}
                self.label_text: list[str] = []
                self.summary_text: list[str] = []
                self._in_summary = False
                self._in_label = False

            def handle_starttag(self, tag, attrs):
                attr_map = {k: ("" if v is None else v) for k, v in attrs}
                if (
                    tag == "summary"
                    and "data-multiselect-trigger" in attr_map
                    and attr_map.get("id") == trigger_id
                ):
                    self.trigger_attrs = attr_map
                elif (
                    tag == "div"
                    and "data-multiselect-panel" in attr_map
                    and attr_map.get("aria-labelledby") == label_id
                ):
                    self.group_attrs = attr_map
                elif (
                    tag == "span"
                    and "data-multiselect-summary" in attr_map
                    and attr_map.get("id") == summary_id
                ):
                    self._in_summary = True
                elif tag == "span" and attr_map.get("id") == label_id:
                    self._in_label = True
                elif (
                    tag == "input"
                    and attr_map.get("type") == "checkbox"
                    and attr_map.get("name") == field_name
                ):
                    self.checkboxes[attr_map["value"]] = "checked" in attr_map

            def handle_endtag(self, tag):
                if tag == "span":
                    self._in_summary = False
                    self._in_label = False

            def handle_data(self, data):
                if self._in_summary:
                    self.summary_text.append(data)
                if self._in_label:
                    self.label_text.append(data)

        parser = _Parser()
        parser.feed(response.content.decode("utf-8"))
        return {
            "checkboxes": parser.checkboxes,
            "checked": {code for code, is_checked in parser.checkboxes.items() if is_checked},
            "trigger_attrs": parser.trigger_attrs,
            "group_attrs": parser.group_attrs,
            "label": "".join(parser.label_text).strip(),
            "summary": "".join(parser.summary_text).strip(),
        }

    def _parse_category_multiselect(self, response) -> dict:
        return self._parse_multiselect(response, "the_loai")

    def test_multi_category_union_deduplication_and_single_legacy_value(self):
        tl_kh = TheLoai.objects.create(ma_the_loai="TL-KH", ten_the_loai="Khoa học")
        book_kh = Sach.objects.create(
            ma_sach="BK-005",
            isbn="9786041000005",
            ten_sach="Vũ trụ học",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=180000,
            nha_xuat_ban=self.nxb_tre,
        )
        book_kh.tac_gia.add(self.tg_carnegie)
        book_kh.the_loai.add(tl_kh)

        self.client.force_login(self.admin_user)
        for url_name in ("books:search", "books:manage_list"):
            with self.subTest(url_name=url_name, case="union"):
                res = self.client.get(reverse(url_name), {"the_loai": ["TL-KN", "TL-KH"]})
                self.assertEqual(res.status_code, 200)
                self.assertTrue(res.context["is_search"])
                self.assertEqual(self._result_codes(res), ["BK-005", "BK-003", "BK-002"])

            with self.subTest(url_name=url_name, case="overlap_no_duplicate_book"):
                res = self.client.get(reverse(url_name), {"the_loai": ["TL-VH", "TL-CU"]})
                self.assertEqual(self._result_codes(res), ["BK-004", "BK-001"])

            with self.subTest(url_name=url_name, case="duplicate_param_harmless"):
                res = self.client.get(reverse(url_name), {"the_loai": ["TL-CU", "TL-CU"]})
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.context["form"].errors, {})
                self.assertEqual(self._result_codes(res), ["BK-001"])

            with self.subTest(url_name=url_name, case="single_legacy_value"):
                res = self.client.get(reverse(url_name), {"the_loai": "TL-KN"})
                self.assertTrue(res.context["is_search"])
                self.assertEqual(self._result_codes(res), ["BK-003", "BK-002"])

            with self.subTest(url_name=url_name, case="blank_entries_ignored"):
                res = self.client.get(reverse(url_name), {"the_loai": ["", "TL-CU", ""]})
                self.assertEqual(res.context["form"].errors, {})
                self.assertEqual(self._result_codes(res), ["BK-001"])

    def test_multi_category_combines_as_single_condition_under_and_and_or(self):
        tl_kh = TheLoai.objects.create(ma_the_loai="TL-KH", ten_the_loai="Khoa học")
        book_kh = Sach.objects.create(
            ma_sach="BK-005",
            isbn="9786041000005",
            ten_sach="Vũ trụ học",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=180000,
            nha_xuat_ban=self.nxb_tre,
        )
        book_kh.tac_gia.add(self.tg_carnegie)
        book_kh.the_loai.add(tl_kh)

        self.client.force_login(self.admin_user)
        for url_name in ("books:search", "books:manage_list"):
            with self.subTest(url_name=url_name, mode="and"):
                res = self.client.get(
                    reverse(url_name),
                    {"q": "carnegie", "the_loai": ["TL-KN", "TL-CU"], "ket_hop": "AND"},
                )
                self.assertEqual(self._result_codes(res), ["BK-002"])

            with self.subTest(url_name=url_name, mode="or"):
                res = self.client.get(
                    reverse(url_name),
                    {"q": "vu tru", "the_loai": ["TL-CU", "TL-KN"], "ket_hop": "OR"},
                )
                self.assertEqual(
                    self._result_codes(res), ["BK-005", "BK-003", "BK-002", "BK-001"]
                )

    def test_multi_category_search_is_not_capped_at_20(self):
        extra = [
            Sach(
                ma_sach=f"MC-{idx:03d}",
                isbn=f"9786043400{idx:03d}",
                ten_sach=f"Sách nhiều thể loại {idx:03d}",
                nam_xuat_ban=2024,
                gia_ban_hien_hanh=90000,
                nha_xuat_ban=self.nxb_tre,
            )
            for idx in range(1, 25)
        ]
        Sach.objects.bulk_create(extra)
        SachTheLoai.objects.bulk_create(
            [
                SachTheLoai(
                    sach=book,
                    the_loai=self.tl_vh if idx % 2 == 0 else self.tl_kn,
                )
                for idx, book in enumerate(extra)
            ]
        )
        self.client.force_login(self.admin_user)
        res = self.client.get(
            reverse("books:search"), {"the_loai": ["TL-VH", "TL-KN"]}
        )
        self.assertTrue(res.context["is_search"])
        self.assertEqual(res.context["result_count"], 28)
        codes_p1 = self._result_codes(res)
        self.assertEqual(len(codes_p1), 20)
        res_p2 = self.client.get(
            reverse("books:search"), {"the_loai": ["TL-VH", "TL-KN"], "page": "2"}
        )
        codes_p2 = self._result_codes(res_p2)
        self.assertEqual(len(codes_p2), 8)
        self.assertTrue(set(codes_p1).isdisjoint(codes_p2))
        self.assertEqual(len(set(codes_p1) | set(codes_p2)), 28)

    def test_multi_category_unknown_code_shows_error_without_500(self):
        self.client.force_login(self.admin_user)
        cases = (
            (["UNKNOWN"], set(), "Tất cả"),
            (["TL-VH", "UNKNOWN"], {"TL-VH"}, "Văn học"),
        )
        for url_name in ("books:search", "books:manage_list"):
            for values, expected_checked, expected_summary in cases:
                with self.subTest(url_name=url_name, values=values):
                    with patch("apps.books.views.query_books") as mock_query:
                        res = self.client.get(reverse(url_name), {"the_loai": values})
                    mock_query.assert_not_called()
                    self.assertEqual(res.status_code, 200)
                    self.assertFalse(res.context["show_results"])
                    self.assertEqual(
                        res.context["form"].errors.get("the_loai"),
                        ["Thể loại đã chọn không tồn tại."],
                    )
                    self.assertContains(res, 'id="id_the_loai_error"')
                    self.assertContains(res, "Thể loại đã chọn không tồn tại.")
                    widget = self._parse_category_multiselect(res)
                    self.assertEqual(widget["checked"], expected_checked)
                    self.assertEqual(widget["summary"], expected_summary)
                    self.assertEqual(widget["trigger_attrs"].get("aria-invalid"), "true")
                    self.assertEqual(
                        widget["trigger_attrs"].get("aria-describedby"),
                        "id_the_loai_error",
                    )

    def test_multi_category_preserved_in_back_and_pagination_links(self):
        def raw_hrefs_starting_with(response, prefix: str) -> list[str]:
            body = response.content.decode("utf-8")
            return [
                href
                for href in re.findall(r'href="([^"]+)"', body)
                if href.startswith(prefix)
            ]

        self.client.force_login(self.admin_user)
        search_res = self.client.get(
            reverse("books:search"),
            {
                "q": "nguyen",
                "the_loai": ["TL-VH", "TL-CU"],
                "ket_hop": "OR",
                "sap_xep": "gia_asc",
            },
        )
        first_search_code = self._result_codes(search_res)[0]
        search_detail_hrefs = raw_hrefs_starting_with(
            search_res, f"/books/{first_search_code}/?"
        )
        self.assertTrue(search_detail_hrefs)
        raw_detail_href = search_detail_hrefs[0]
        self.assertIn("the_loai=TL-VH&amp;the_loai=TL-CU", raw_detail_href)
        detail_url = html.unescape(raw_detail_href)
        detail_query = parse_qs(urlparse(detail_url).query)
        self.assertEqual(detail_query.get("the_loai"), ["TL-VH", "TL-CU"])
        self.assertEqual(detail_query.get("sap_xep"), ["gia_asc"])

        detail_res = self.client.get(detail_url)
        search_back_hrefs = raw_hrefs_starting_with(detail_res, "/books/?")
        self.assertTrue(search_back_hrefs)
        raw_back_href = search_back_hrefs[0]
        self.assertIn("the_loai=TL-VH&amp;the_loai=TL-CU", raw_back_href)
        self.assertEqual(
            parse_qs(urlparse(html.unescape(raw_back_href)).query).get("the_loai"),
            ["TL-VH", "TL-CU"],
        )

        swapped_res = self.client.get(
            reverse("books:search"),
            {"the_loai": ["TL-VH", "TL-KN"], "gia_tu": "200000", "gia_den": "80000"},
        )
        first_swapped_code = self._result_codes(swapped_res)[0]
        swapped_hrefs = raw_hrefs_starting_with(
            swapped_res, f"/books/{first_swapped_code}/?"
        )
        self.assertTrue(swapped_hrefs)
        self.assertIn("the_loai=TL-VH&amp;the_loai=TL-KN", swapped_hrefs[0])
        swapped_query = parse_qs(urlparse(html.unescape(swapped_hrefs[0])).query)
        self.assertEqual(swapped_query.get("the_loai"), ["TL-VH", "TL-KN"])
        self.assertEqual(swapped_query.get("gia_tu"), ["80000"])
        self.assertEqual(swapped_query.get("gia_den"), ["200000"])

        extra = [
            Sach(
                ma_sach=f"MP-{idx:03d}",
                isbn=f"9786043500{idx:03d}",
                ten_sach=f"Sách phân trang TL {idx:03d}",
                nam_xuat_ban=2024,
                gia_ban_hien_hanh=85000,
                nha_xuat_ban=self.nxb_tre,
            )
            for idx in range(1, 21)
        ]
        Sach.objects.bulk_create(extra)
        SachTheLoai.objects.bulk_create(
            [
                SachTheLoai(
                    sach=book,
                    the_loai=self.tl_vh if idx % 2 == 0 else self.tl_kn,
                )
                for idx, book in enumerate(extra)
            ]
        )

        page1 = self.client.get(
            reverse("books:manage_list"),
            {"the_loai": ["TL-VH", "TL-KN"]},
        )
        first_page1_code = self._result_codes(page1)[0]
        page1_detail_hrefs = raw_hrefs_starting_with(
            page1, f"/books/{first_page1_code}/?"
        )
        self.assertTrue(page1_detail_hrefs)
        self.assertIn("the_loai=TL-VH&amp;the_loai=TL-KN", page1_detail_hrefs[0])
        self.assertIn("source=manage", page1_detail_hrefs[0])

        page1_nav_hrefs = raw_hrefs_starting_with(page1, "/books/manage/?")
        page2_hrefs = [
            href
            for href in page1_nav_hrefs
            if parse_qs(urlparse(html.unescape(href)).query).get("page") == ["2"]
        ]
        # Both numbered page "2" link and "Sau" link appear in rendered HTML.
        self.assertGreaterEqual(len(page2_hrefs), 2)
        for raw_href in page2_hrefs:
            self.assertIn("the_loai=TL-VH&amp;the_loai=TL-KN", raw_href)
            next_query = parse_qs(urlparse(html.unescape(raw_href)).query)
            self.assertEqual(next_query.get("the_loai"), ["TL-VH", "TL-KN"])

        page2 = self.client.get(html.unescape(page2_hrefs[0]))
        self.assertEqual(len(self._result_codes(page2)), 4)
        page2_nav_hrefs = raw_hrefs_starting_with(page2, "/books/manage/?")
        prev_hrefs = [
            href
            for href in page2_nav_hrefs
            if parse_qs(urlparse(html.unescape(href)).query).get("page") == ["1"]
        ]
        # Both "Trước" link and numbered page "1" link appear in rendered HTML.
        self.assertGreaterEqual(len(prev_hrefs), 2)
        for raw_href in prev_hrefs:
            self.assertIn("the_loai=TL-VH&amp;the_loai=TL-KN", raw_href)
            prev_query = parse_qs(urlparse(html.unescape(raw_href)).query)
            self.assertEqual(prev_query.get("the_loai"), ["TL-VH", "TL-KN"])

        first_page2_code = self._result_codes(page2)[0]
        page2_detail_hrefs = raw_hrefs_starting_with(
            page2, f"/books/{first_page2_code}/?"
        )
        self.assertTrue(page2_detail_hrefs)
        raw_manage_detail_href = page2_detail_hrefs[0]
        self.assertIn("the_loai=TL-VH&amp;the_loai=TL-KN", raw_manage_detail_href)
        manage_detail_url = html.unescape(raw_manage_detail_href)
        manage_detail_query = parse_qs(urlparse(manage_detail_url).query)
        self.assertEqual(manage_detail_query.get("the_loai"), ["TL-VH", "TL-KN"])
        self.assertEqual(manage_detail_query.get("source"), ["manage"])
        self.assertEqual(manage_detail_query.get("page"), ["2"])

        manage_detail_res = self.client.get(manage_detail_url)
        manage_back_hrefs = raw_hrefs_starting_with(manage_detail_res, "/books/manage/?")
        self.assertTrue(manage_back_hrefs)
        raw_manage_back_href = manage_back_hrefs[0]
        self.assertIn("the_loai=TL-VH&amp;the_loai=TL-KN", raw_manage_back_href)
        manage_back_query = parse_qs(urlparse(html.unescape(raw_manage_back_href)).query)
        self.assertEqual(manage_back_query.get("the_loai"), ["TL-VH", "TL-KN"])
        self.assertEqual(manage_back_query.get("page"), ["2"])

    def test_multi_category_widget_checked_state_summary_and_label(self):
        self.client.force_login(self.admin_user)
        cases = (
            ({}, set(), "Tất cả"),
            ({"the_loai": ""}, set(), "Tất cả"),
            ({"the_loai": "TL-VH"}, {"TL-VH"}, "Văn học"),
            ({"the_loai": ["TL-VH", "TL-VH"]}, {"TL-VH"}, "Văn học"),
            ({"the_loai": ["TL-VH", "TL-KN"]}, {"TL-VH", "TL-KN"}, "2 thể loại"),
            (
                {"the_loai": ["TL-VH", "TL-KN", "TL-CU"]},
                {"TL-VH", "TL-KN", "TL-CU"},
                "3 thể loại",
            ),
        )
        for url_name in ("books:search", "books:manage_list"):
            for params, expected_checked, expected_summary in cases:
                with self.subTest(url_name=url_name, params=params):
                    res = self.client.get(reverse(url_name), params)
                    self.assertEqual(res.status_code, 200)
                    widget = self._parse_category_multiselect(res)
                    self.assertEqual(
                        set(widget["checkboxes"].keys()), {"TL-VH", "TL-KN", "TL-CU"}
                    )
                    self.assertEqual(widget["checked"], expected_checked)
                    self.assertEqual(widget["summary"], expected_summary)
                    self.assertEqual(widget["label"], "Thể loại")
                    self.assertIn(
                        "id_the_loai_label",
                        widget["trigger_attrs"].get("aria-labelledby", "").split(),
                    )
                    self.assertEqual(widget["group_attrs"].get("role"), "group")
                    self.assertEqual(
                        widget["group_attrs"].get("aria-labelledby"),
                        "id_the_loai_label",
                    )

    def test_multi_category_with_status_sort_and_sales_visibility(self):
        stopped_kn = Sach.objects.create(
            ma_sach="BK-005",
            isbn="9786041000005",
            ten_sach="Kỹ năng ngừng bán",
            nam_xuat_ban=2021,
            gia_ban_hien_hanh=95000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            nha_xuat_ban=self.nxb_tre,
        )
        stopped_kn.tac_gia.add(self.tg_carnegie)
        stopped_kn.the_loai.add(self.tl_kn)

        self.client.force_login(self.admin_user)
        active_desc = self.client.get(
            reverse("books:search"),
            {
                "the_loai": ["TL-VH", "TL-KN"],
                "trang_thai": TrangThaiKinhDoanh.DANG_KINH_DOANH,
                "sap_xep": "gia_desc",
            },
        )
        self.assertEqual(self._result_codes(active_desc), ["BK-003", "BK-002", "BK-001"])

        stopped_asc = self.client.get(
            reverse("books:search"),
            {
                "the_loai": ["TL-VH", "TL-KN"],
                "trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                "sap_xep": "gia_asc",
            },
        )
        self.assertEqual(self._result_codes(stopped_asc), ["BK-005", "BK-004"])

        stopped_or = self.client.get(
            reverse("books:search"),
            {
                "q": "pho nho",
                "the_loai": ["TL-KN", "TL-CU"],
                "ket_hop": "OR",
                "trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            },
        )
        self.assertEqual(self._result_codes(stopped_or), ["BK-005"])

        self.client.force_login(self.sales_user)
        sales_union = self.client.get(
            reverse("books:search"), {"the_loai": ["TL-VH", "TL-KN"]}
        )
        self.assertEqual(self._result_codes(sales_union), ["BK-003", "BK-002", "BK-001"])

        sales_or = self.client.get(
            reverse("books:search"),
            {"q": "nguyen", "the_loai": ["TL-VH", "TL-KN"], "ket_hop": "OR"},
        )
        self.assertEqual(self._result_codes(sales_or), ["BK-003", "BK-002", "BK-001"])

    def test_multi_category_database_error_on_category_load(self):
        self.client.force_login(self.admin_user)
        with patch(
            "apps.books.views.get_category_choices",
            side_effect=DatabaseError("db down"),
        ):
            res = self.client.get(
                reverse("books:search"),
                {"q": "minh", "the_loai": ["TL-VH", "TL-KN"]},
            )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Không thể tải dữ liệu sách. Vui lòng thử lại.")
        self.assertEqual(res.context["form"].errors, {})
        self.assertEqual(res.context["form"]["the_loai"].value(), ["TL-VH", "TL-KN"])

    def _raw_hrefs_starting_with(self, response, prefix: str) -> list[str]:
        body = response.content.decode("utf-8")
        return [
            href
            for href in re.findall(r'href="([^"]+)"', body)
            if href.startswith(prefix)
        ]

    def test_multi_status_values_both_legacy_and_uncapped(self):
        active = TrangThaiKinhDoanh.DANG_KINH_DOANH
        stopped = TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        self.client.force_login(self.admin_user)

        for url_name in ("books:search", "books:manage_list"):
            with self.subTest(url_name=url_name, case="one_active"):
                res = self.client.get(reverse(url_name), {"trang_thai": [active]})
                self.assertTrue(res.context["is_search"])
                self.assertEqual(self._result_codes(res), ["BK-003", "BK-002", "BK-001"])

            with self.subTest(url_name=url_name, case="one_stopped_legacy"):
                res = self.client.get(reverse(url_name), {"trang_thai": stopped})
                self.assertTrue(res.context["is_search"])
                self.assertEqual(self._result_codes(res), ["BK-004"])

            with self.subTest(url_name=url_name, case="both_statuses"):
                res = self.client.get(
                    reverse(url_name), {"trang_thai": [active, stopped]}
                )
                self.assertTrue(res.context["is_search"])
                self.assertEqual(
                    self._result_codes(res), ["BK-004", "BK-003", "BK-002", "BK-001"]
                )

            with self.subTest(url_name=url_name, case="duplicate_and_blank"):
                res = self.client.get(
                    reverse(url_name), {"trang_thai": ["", stopped, stopped, ""]}
                )
                self.assertEqual(res.context["form"].errors, {})
                self.assertEqual(self._result_codes(res), ["BK-004"])

        # Ticking both statuses still counts as a search condition and stays uncapped.
        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"MS-{idx:03d}",
                    isbn=f"9786043600{idx:03d}",
                    ten_sach=f"Sách trạng thái {idx:03d}",
                    nam_xuat_ban=2024,
                    gia_ban_hien_hanh=90000,
                    trang_thai_kinh_doanh=active if idx % 2 == 0 else stopped,
                    nha_xuat_ban=self.nxb_tre,
                )
                for idx in range(1, 22)
            ]
        )
        both_res = self.client.get(
            reverse("books:search"), {"trang_thai": [active, stopped]}
        )
        self.assertTrue(both_res.context["is_search"])
        self.assertEqual(both_res.context["result_count"], 25)
        self.assertEqual(len(self._result_codes(both_res)), 20)
        both_p2 = self.client.get(
            reverse("books:search"), {"trang_thai": [active, stopped], "page": "2"}
        )
        self.assertEqual(len(self._result_codes(both_p2)), 5)

    def test_multi_status_always_and_under_or_mode(self):
        active = TrangThaiKinhDoanh.DANG_KINH_DOANH
        stopped = TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        stopped_kn = Sach.objects.create(
            ma_sach="BK-005",
            isbn="9786041000005",
            ten_sach="Kỹ năng ngừng bán",
            nam_xuat_ban=2021,
            gia_ban_hien_hanh=95000,
            trang_thai_kinh_doanh=stopped,
            nha_xuat_ban=self.nxb_tre,
        )
        stopped_kn.tac_gia.add(self.tg_carnegie)
        stopped_kn.the_loai.add(self.tl_kn)

        stopped_other = Sach.objects.create(
            ma_sach="BK-006",
            isbn="9786041000006",
            ten_sach="Tác phẩm không khớp",
            nam_xuat_ban=2019,
            gia_ban_hien_hanh=70000,
            trang_thai_kinh_doanh=stopped,
            nha_xuat_ban=self.nxb_kd,
        )
        stopped_other.tac_gia.add(self.tg_lan)
        stopped_other.the_loai.add(self.tl_cu)

        self.client.force_login(self.admin_user)
        for url_name in ("books:search", "books:manage_list"):
            with self.subTest(url_name=url_name, statuses="both"):
                res = self.client.get(
                    reverse(url_name),
                    {
                        "q": "nguyen",
                        "the_loai": ["TL-KN"],
                        "trang_thai": [active, stopped],
                        "ket_hop": "OR",
                    },
                )
                # BK-006 matches neither keyword nor category even though both statuses are ticked.
                self.assertEqual(
                    self._result_codes(res),
                    ["BK-005", "BK-004", "BK-003", "BK-002", "BK-001"],
                )

    def test_sales_ignores_multiple_status_parameters(self):
        active = TrangThaiKinhDoanh.DANG_KINH_DOANH
        stopped = TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        self.client.force_login(self.sales_user)

        for values in ([stopped], [active, stopped], [stopped, "abc"]):
            with self.subTest(trang_thai=values):
                res = self.client.get(reverse("books:search"), {"trang_thai": values})
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.context["form"].errors, {})
                self.assertFalse(res.context["is_search"])
                self.assertNotContains(res, 'name="trang_thai"')
                self.assertEqual(self._result_codes(res), ["BK-003", "BK-002", "BK-001"])
                self.assertNotContains(res, "trang_thai=")

        detail_res = self.client.get(
            reverse("books:detail", kwargs={"ma_sach": "BK-001"}),
            {"q": "nguyen", "trang_thai": [active, stopped]},
        )
        back_hrefs = self._raw_hrefs_starting_with(detail_res, "/books/?")
        self.assertTrue(back_hrefs)
        self.assertNotIn("trang_thai=", back_hrefs[0])

        direct_codes = [
            book.ma_sach
            for book in query_books(
                {SALES}, BookSearchCriteria(trang_thai=(active, stopped))
            )
        ]
        self.assertEqual(direct_codes, ["BK-003", "BK-002", "BK-001"])

    def test_multi_status_unknown_value_shows_error_without_500(self):
        active = TrangThaiKinhDoanh.DANG_KINH_DOANH
        self.client.force_login(self.admin_user)
        cases = (
            (["abc"], set(), "Tất cả"),
            ([active, "abc"], {active}, "Đang kinh doanh"),
        )
        for url_name in ("books:search", "books:manage_list"):
            for values, expected_checked, expected_summary in cases:
                with self.subTest(url_name=url_name, values=values):
                    with patch("apps.books.views.query_books") as mock_query:
                        res = self.client.get(reverse(url_name), {"trang_thai": values})
                    mock_query.assert_not_called()
                    self.assertEqual(res.status_code, 200)
                    self.assertFalse(res.context["show_results"])
                    self.assertEqual(
                        res.context["form"].errors.get("trang_thai"),
                        ["Trạng thái kinh doanh đã chọn không hợp lệ."],
                    )
                    self.assertContains(res, 'id="id_trang_thai_error"')
                    self.assertContains(
                        res, "Trạng thái kinh doanh đã chọn không hợp lệ."
                    )
                    widget = self._parse_multiselect(res, "trang_thai")
                    self.assertEqual(widget["checked"], expected_checked)
                    self.assertEqual(widget["summary"], expected_summary)
                    self.assertEqual(widget["trigger_attrs"].get("aria-invalid"), "true")
                    self.assertEqual(
                        widget["trigger_attrs"].get("aria-describedby"),
                        "id_trang_thai_error",
                    )

    def test_multi_status_widget_checked_state_summary_and_label(self):
        active = TrangThaiKinhDoanh.DANG_KINH_DOANH
        stopped = TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        self.client.force_login(self.admin_user)
        cases = (
            ({}, set(), "Tất cả"),
            ({"trang_thai": ""}, set(), "Tất cả"),
            ({"trang_thai": active}, {active}, "Đang kinh doanh"),
            ({"trang_thai": stopped}, {stopped}, "Ngừng kinh doanh"),
            ({"trang_thai": [active, active]}, {active}, "Đang kinh doanh"),
            ({"trang_thai": [active, stopped]}, {active, stopped}, "2 trạng thái"),
        )
        for url_name in ("books:search", "books:manage_list"):
            for params, expected_checked, expected_summary in cases:
                with self.subTest(url_name=url_name, params=params):
                    res = self.client.get(reverse(url_name), params)
                    self.assertEqual(res.status_code, 200)
                    widget = self._parse_multiselect(res, "trang_thai")
                    self.assertEqual(set(widget["checkboxes"].keys()), {active, stopped})
                    self.assertNotIn("", widget["checkboxes"])
                    self.assertEqual(widget["checked"], expected_checked)
                    self.assertEqual(widget["summary"], expected_summary)
                    self.assertEqual(widget["label"], "Trạng thái")
                    self.assertIn(
                        "id_trang_thai_label",
                        widget["trigger_attrs"].get("aria-labelledby", "").split(),
                    )
                    self.assertEqual(widget["group_attrs"].get("role"), "group")
                    self.assertEqual(
                        widget["group_attrs"].get("aria-labelledby"),
                        "id_trang_thai_label",
                    )

    def test_multi_status_preserved_in_rendered_hrefs(self):
        active = TrangThaiKinhDoanh.DANG_KINH_DOANH
        stopped = TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        expected_pair = f"trang_thai={active}&amp;trang_thai={stopped}"
        self.client.force_login(self.admin_user)

        search_res = self.client.get(
            reverse("books:search"),
            {"trang_thai": [active, stopped], "sap_xep": "gia_asc"},
        )
        first_search_code = self._result_codes(search_res)[0]
        search_detail_hrefs = self._raw_hrefs_starting_with(
            search_res, f"/books/{first_search_code}/?"
        )
        self.assertTrue(search_detail_hrefs)
        self.assertIn(expected_pair, search_detail_hrefs[0])

        detail_res = self.client.get(html.unescape(search_detail_hrefs[0]))
        search_back_hrefs = self._raw_hrefs_starting_with(detail_res, "/books/?")
        self.assertTrue(search_back_hrefs)
        self.assertIn(expected_pair, search_back_hrefs[0])
        self.assertEqual(
            parse_qs(urlparse(html.unescape(search_back_hrefs[0])).query).get(
                "trang_thai"
            ),
            [active, stopped],
        )

        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"SP-{idx:03d}",
                    isbn=f"9786043700{idx:03d}",
                    ten_sach=f"Sách phân trang TT {idx:03d}",
                    nam_xuat_ban=2024,
                    gia_ban_hien_hanh=85000,
                    trang_thai_kinh_doanh=active if idx % 2 == 0 else stopped,
                    nha_xuat_ban=self.nxb_tre,
                )
                for idx in range(1, 20)
            ]
        )
        page1 = self.client.get(
            reverse("books:manage_list"),
            {"trang_thai": [active, stopped]},
        )
        first_page1_code = self._result_codes(page1)[0]
        page1_detail_hrefs = self._raw_hrefs_starting_with(
            page1, f"/books/{first_page1_code}/?"
        )
        self.assertTrue(page1_detail_hrefs)
        self.assertIn(expected_pair, page1_detail_hrefs[0])

        page2_hrefs = [
            href
            for href in self._raw_hrefs_starting_with(page1, "/books/manage/?")
            if parse_qs(urlparse(html.unescape(href)).query).get("page") == ["2"]
        ]
        self.assertGreaterEqual(len(page2_hrefs), 2)
        for raw_href in page2_hrefs:
            self.assertIn(expected_pair, raw_href)

        page2 = self.client.get(html.unescape(page2_hrefs[0]))
        prev_hrefs = [
            href
            for href in self._raw_hrefs_starting_with(page2, "/books/manage/?")
            if parse_qs(urlparse(html.unescape(href)).query).get("page") == ["1"]
        ]
        self.assertGreaterEqual(len(prev_hrefs), 2)
        for raw_href in prev_hrefs:
            self.assertIn(expected_pair, raw_href)

        first_page2_code = self._result_codes(page2)[0]
        page2_detail_hrefs = self._raw_hrefs_starting_with(
            page2, f"/books/{first_page2_code}/?"
        )
        self.assertTrue(page2_detail_hrefs)
        self.assertIn(expected_pair, page2_detail_hrefs[0])

        manage_detail_res = self.client.get(html.unescape(page2_detail_hrefs[0]))
        manage_back_hrefs = self._raw_hrefs_starting_with(
            manage_detail_res, "/books/manage/?"
        )
        self.assertTrue(manage_back_hrefs)
        self.assertIn(expected_pair, manage_back_hrefs[0])
        self.assertEqual(
            parse_qs(urlparse(html.unescape(manage_back_hrefs[0])).query).get("page"),
            ["2"],
        )

    def test_multi_status_combines_with_multi_category_and_sort(self):
        active = TrangThaiKinhDoanh.DANG_KINH_DOANH
        stopped = TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        tl_kh = TheLoai.objects.create(ma_the_loai="TL-KH", ten_the_loai="Khoa học")
        book_kh = Sach.objects.create(
            ma_sach="BK-005",
            isbn="9786041000005",
            ten_sach="Khoa học ngừng bán",
            nam_xuat_ban=2022,
            gia_ban_hien_hanh=60000,
            trang_thai_kinh_doanh=stopped,
            nha_xuat_ban=self.nxb_tre,
        )
        book_kh.the_loai.add(tl_kh)

        self.client.force_login(self.admin_user)
        res = self.client.get(
            reverse("books:search"),
            {
                "the_loai": ["TL-VH", "TL-KN"],
                "trang_thai": [active, stopped],
                "sap_xep": "gia_asc",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            self._result_codes(res), ["BK-001", "BK-004", "BK-002", "BK-003"]
        )
        cat_widget = self._parse_multiselect(res, "the_loai")
        status_widget = self._parse_multiselect(res, "trang_thai")
        self.assertEqual(cat_widget["summary"], "2 thể loại")
        self.assertEqual(status_widget["summary"], "2 trạng thái")
        detail_hrefs = self._raw_hrefs_starting_with(res, "/books/BK-001/?")
        self.assertTrue(detail_hrefs)
        self.assertIn("the_loai=TL-VH&amp;the_loai=TL-KN", detail_hrefs[0])
        self.assertIn(f"trang_thai={active}&amp;trang_thai={stopped}", detail_hrefs[0])

    def test_search_pagination_unfiltered_205_books_and_single_page_hides_nav(self):
        self.client.force_login(self.admin_user)
        search_url = reverse("books:search")
        page_size = book_views.BOOK_LIST_PAGE_SIZE
        self.assertEqual(page_size, 20)
        self.assertEqual(book_views.MANAGE_LIST_PAGE_SIZE, page_size)

        # Single page (4 fixture books) hides pagination nav.
        single_res = self.client.get(search_url)
        self.assertEqual(single_res.context["page_items"], [])
        self.assertNotContains(single_res, '<nav class="pagination"')

        TonKho.objects.all().delete()
        Sach.objects.all().delete()
        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"B-{idx:03d}",
                    isbn=f"978604910{idx:04d}",
                    ten_sach=f"Đầu sách {idx:03d}",
                    nam_xuat_ban=2025,
                    gia_ban_hien_hanh=80000,
                    nha_xuat_ban=self.nxb_tre,
                )
                for idx in range(1, page_size + 1)
            ]
        )
        exact_page_res = self.client.get(search_url)
        self.assertEqual(exact_page_res.context["result_count"], 20)
        self.assertEqual(len(self._result_codes(exact_page_res)), 20)
        self.assertNotContains(exact_page_res, '<nav class="pagination"')

        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"B-{idx:03d}",
                    isbn=f"978604910{idx:04d}",
                    ten_sach=f"Đầu sách {idx:03d}",
                    nam_xuat_ban=2025,
                    gia_ban_hien_hanh=80000,
                    nha_xuat_ban=self.nxb_tre,
                )
                for idx in range(page_size + 1, 206)
            ]
        )

        page1 = self.client.get(search_url)
        self.assertEqual(page1.context["result_count"], 205)
        self.assertEqual(page1.context["page_obj"].number, 1)
        self.assertEqual(page1.context["page_obj"].paginator.num_pages, 11)
        self.assertEqual(
            self._result_codes(page1), [f"B-{idx:03d}" for idx in range(205, 185, -1)]
        )
        self.assertIsNone(page1.context["prev_page_url"])
        self.assertEqual(page1.context["next_page_url"], "/books/?page=2")
        self.assertContains(page1, '<nav class="pagination"')
        self.assertContains(page1, "pagination__ellipsis")
        self.assertContains(
            page1,
            "Hiển thị <strong>1–20</strong> trong tổng số <strong>205</strong> sách, mới nhất trước.",
            html=True,
        )

        page6 = self.client.get(search_url, {"page": "6"})
        self.assertEqual(page6.context["page_obj"].number, 6)
        self.assertEqual(
            self._result_codes(page6), [f"B-{idx:03d}" for idx in range(105, 85, -1)]
        )
        self.assertEqual(page6.context["prev_page_url"], "/books/?page=5")
        self.assertEqual(page6.context["next_page_url"], "/books/?page=7")
        self.assertContains(
            page6,
            "Hiển thị <strong>101–120</strong> trong tổng số <strong>205</strong> sách, mới nhất trước.",
            html=True,
        )

        page11 = self.client.get(search_url, {"page": "11"})
        self.assertEqual(page11.context["page_obj"].number, 11)
        self.assertEqual(
            self._result_codes(page11), [f"B-{idx:03d}" for idx in range(5, 0, -1)]
        )
        self.assertEqual(page11.context["prev_page_url"], "/books/?page=10")
        self.assertIsNone(page11.context["next_page_url"])
        self.assertContains(
            page11,
            "Hiển thị <strong>201–205</strong> trong tổng số <strong>205</strong> sách, mới nhất trước.",
            html=True,
        )

    def test_search_pagination_unfiltered_custom_sort_preserves_sort_and_summary(self):
        TonKho.objects.all().delete()
        Sach.objects.all().delete()
        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"SRT-{idx:03d}",
                    isbn=f"978604920{idx:04d}",
                    ten_sach=f"Cuốn {idx:03d}",
                    nam_xuat_ban=2000 + idx,
                    gia_ban_hien_hanh=50000 + idx * 1000,
                    nha_xuat_ban=self.nxb_tre,
                )
                for idx in range(1, 26)
            ]
        )
        self.client.force_login(self.admin_user)
        sort_labels = dict(SORT_CHOICES)

        for sort_key in ("gia_asc", "ten_asc"):
            with self.subTest(sap_xep=sort_key):
                p1 = self.client.get(reverse("books:search"), {"sap_xep": sort_key})
                self.assertEqual(
                    self._result_codes(p1), [f"SRT-{idx:03d}" for idx in range(1, 21)]
                )
                next_url = p1.context["next_page_url"]
                self.assertTrue(next_url.startswith("/books/?"))
                next_query = parse_qs(urlparse(next_url).query)
                self.assertEqual(next_query.get("sap_xep"), [sort_key])
                self.assertEqual(next_query.get("page"), ["2"])
                self.assertContains(
                    p1,
                    f"Hiển thị <strong>1–20</strong> trong tổng số <strong>25</strong> sách theo thứ tự: {sort_labels[sort_key]}.",
                    html=True,
                )

                p2 = self.client.get(next_url)
                self.assertEqual(
                    self._result_codes(p2), [f"SRT-{idx:03d}" for idx in range(21, 26)]
                )
                prev_url = p2.context["prev_page_url"]
                self.assertTrue(prev_url.startswith("/books/?"))
                prev_query = parse_qs(urlparse(prev_url).query)
                self.assertEqual(prev_query.get("sap_xep"), [sort_key])
                self.assertEqual(prev_query.get("page"), ["1"])
                self.assertContains(
                    p2,
                    f"Hiển thị <strong>21–25</strong> trong tổng số <strong>25</strong> sách theo thứ tự: {sort_labels[sort_key]}.",
                    html=True,
                )

    def test_search_pagination_preserves_multivalue_params_and_detail_back_page(self):
        active = TrangThaiKinhDoanh.DANG_KINH_DOANH
        stopped = TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        extra = [
            Sach(
                ma_sach=f"SP-{idx:03d}",
                isbn=f"978604930{idx:04d}",
                ten_sach=f"Sách đa bộ lọc {idx:03d}",
                nam_xuat_ban=2024,
                gia_ban_hien_hanh=70000 + idx * 1000,
                trang_thai_kinh_doanh=active if idx % 2 == 0 else stopped,
                nha_xuat_ban=self.nxb_tre,
            )
            for idx in range(1, 24)
        ]
        Sach.objects.bulk_create(extra)
        SachTheLoai.objects.bulk_create(
            [
                SachTheLoai(
                    sach=book,
                    the_loai=self.tl_vh if idx % 2 == 0 else self.tl_kn,
                )
                for idx, book in enumerate(extra)
            ]
        )

        self.client.force_login(self.admin_user)
        params = {
            "q": "da bo loc",
            "the_loai": ["TL-VH", "TL-KN"],
            "trang_thai": [active, stopped],
            "sap_xep": "gia_asc",
        }
        page1 = self.client.get(reverse("books:search"), params)
        self.assertEqual(page1.context["result_count"], 23)
        self.assertEqual(len(self._result_codes(page1)), 20)
        self.assertContains(
            page1,
            "Tìm thấy <strong>23</strong> sách phù hợp (hiển thị 1–20).",
            html=True,
        )

        page2_hrefs = [
            href
            for href in self._raw_hrefs_starting_with(page1, "/books/?")
            if parse_qs(urlparse(html.unescape(href)).query).get("page") == ["2"]
        ]
        self.assertGreaterEqual(len(page2_hrefs), 2)
        for raw_href in page2_hrefs:
            self.assertIn("the_loai=TL-VH&amp;the_loai=TL-KN", raw_href)
            self.assertIn(f"trang_thai={active}&amp;trang_thai={stopped}", raw_href)
            query = parse_qs(urlparse(html.unescape(raw_href)).query)
            self.assertEqual(query.get("q"), ["da bo loc"])
            self.assertEqual(query.get("the_loai"), ["TL-VH", "TL-KN"])
            self.assertEqual(query.get("trang_thai"), [active, stopped])
            self.assertEqual(query.get("sap_xep"), ["gia_asc"])

        page2 = self.client.get(html.unescape(page2_hrefs[0]))
        self.assertEqual(
            self._result_codes(page2), ["SP-021", "SP-022", "SP-023"]
        )
        self.assertContains(
            page2,
            "Tìm thấy <strong>23</strong> sách phù hợp (hiển thị 21–23).",
            html=True,
        )

        detail_hrefs = self._raw_hrefs_starting_with(page2, "/books/SP-021/?")
        self.assertTrue(detail_hrefs)
        detail_url = html.unescape(detail_hrefs[0])
        detail_query = parse_qs(urlparse(detail_url).query)
        self.assertEqual(detail_query.get("page"), ["2"])
        self.assertNotIn("source", detail_query)

        detail_res = self.client.get(f"{detail_url}&ignored=1")
        back_url = detail_res.context["back_url"]
        self.assertTrue(back_url.startswith("/books/?"))
        back_query = parse_qs(urlparse(back_url).query)
        self.assertEqual(back_query.get("q"), ["da bo loc"])
        self.assertEqual(back_query.get("the_loai"), ["TL-VH", "TL-KN"])
        self.assertEqual(back_query.get("trang_thai"), [active, stopped])
        self.assertEqual(back_query.get("sap_xep"), ["gia_asc"])
        self.assertEqual(back_query.get("page"), ["2"])
        self.assertNotIn("ignored", back_query)

        returned = self.client.get(back_url)
        self.assertEqual(returned.status_code, 200)
        self.assertEqual(returned.context["page_obj"].number, 2)
        self.assertEqual(
            self._result_codes(returned), ["SP-021", "SP-022", "SP-023"]
        )

    def test_search_pagination_unfiltered_back_link_and_invalid_pages(self):
        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"IV-{idx:03d}",
                    isbn=f"978604940{idx:04d}",
                    ten_sach=f"Sách kiểm thử trang {idx:03d}",
                    nam_xuat_ban=2024,
                    gia_ban_hien_hanh=90000,
                    nha_xuat_ban=self.nxb_tre,
                )
                for idx in range(1, 22)
            ]
        )
        self.client.force_login(self.admin_user)
        search_url = reverse("books:search")

        for raw_page, expected_page in (
            ("abc", 1),
            ("0", 1),
            ("-3", 1),
            ("999", 2),
            ("9" * 5000, 1),
        ):
            with self.subTest(scope="unfiltered", raw_page=raw_page[:10]):
                res = self.client.get(search_url, {"page": raw_page})
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.context["page_obj"].number, expected_page)
            with self.subTest(scope="filtered", raw_page=raw_page[:10]):
                res = self.client.get(
                    search_url, {"q": "kiem thu trang", "page": raw_page}
                )
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.context["page_obj"].number, expected_page)

        # Unfiltered page 1 omits page from detail URL; clamped page 999 uses resolved page 2.
        page1 = self.client.get(search_url)
        self.assertNotIn("page=", page1.context["book_rows"][0]["detail_url"])

        clamped = self.client.get(search_url, {"page": "999"})
        clamped_detail_url = clamped.context["book_rows"][0]["detail_url"]
        self.assertTrue(clamped_detail_url.endswith("?page=2"))
        detail_res = self.client.get(clamped_detail_url)
        self.assertEqual(detail_res.context["back_url"], "/books/?page=2")

        # Empty match set with high page number does not error or show pagination nav.
        empty_high = self.client.get(
            search_url, {"q": "khong-ton-tai", "page": "999"}
        )
        self.assertEqual(empty_high.status_code, 200)
        self.assertContains(empty_high, "Không tìm thấy sách phù hợp.")
        self.assertNotContains(empty_high, '<nav class="pagination"')

    def test_search_pagination_sales_scope_excludes_discontinued_from_counts(self):
        TonKho.objects.all().delete()
        Sach.objects.all().delete()
        books = [
            Sach(
                ma_sach=f"ACT-{idx:03d}",
                isbn=f"978604950{idx:04d}",
                ten_sach=f"Sách đang bán {idx:03d}",
                nam_xuat_ban=2025,
                gia_ban_hien_hanh=90000,
                trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
                nha_xuat_ban=self.nxb_tre,
            )
            for idx in range(1, 23)
        ] + [
            Sach(
                ma_sach=f"ZZZ-{idx:03d}",
                isbn=f"978604960{idx:04d}",
                ten_sach=f"Sách ngừng bán {idx:03d}",
                nam_xuat_ban=2025,
                gia_ban_hien_hanh=90000,
                trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                nha_xuat_ban=self.nxb_tre,
            )
            for idx in range(1, 6)
        ]
        Sach.objects.bulk_create(books)
        search_url = reverse("books:search")

        self.client.force_login(self.admin_user)
        admin_p1 = self.client.get(search_url)
        self.assertEqual(admin_p1.context["result_count"], 27)
        admin_p2 = self.client.get(search_url, {"page": "2"})
        self.assertEqual(len(self._result_codes(admin_p2)), 7)

        self.client.force_login(self.sales_user)
        sales_p1 = self.client.get(search_url)
        self.assertEqual(sales_p1.context["result_count"], 22)
        self.assertEqual(sales_p1.context["page_obj"].paginator.num_pages, 2)
        self.assertContains(
            sales_p1,
            "Hiển thị <strong>1–20</strong> trong tổng số <strong>22</strong> sách, mới nhất trước.",
            html=True,
        )
        sales_p2 = self.client.get(
            search_url,
            {"trang_thai": TrangThaiKinhDoanh.NGUNG_KINH_DOANH, "page": "2"},
        )
        self.assertEqual(sales_p2.context["result_count"], 22)
        self.assertEqual(self._result_codes(sales_p2), ["ACT-002", "ACT-001"])
        self.assertNotIn("trang_thai=", sales_p2.context["prev_page_url"])
        self.assertEqual(sales_p2.context["book_rows"][0]["detail_url"], "/books/ACT-002/?page=2")
        all_sales_codes = set(self._result_codes(sales_p1)) | set(
            self._result_codes(sales_p2)
        )
        self.assertFalse(any(code.startswith("ZZZ-") for code in all_sales_codes))

    def test_search_pagination_database_error_shows_load_error(self):
        self.client.force_login(self.admin_user)
        with patch(
            "apps.books.views._paginate_books", side_effect=DatabaseError("db down")
        ):
            res = self.client.get(reverse("books:search"))
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.context["show_results"])
        self.assertContains(res, "Không thể tải dữ liệu sách. Vui lòng thử lại.")
        self.assertNotContains(res, '<nav class="pagination"')


class BookManagementServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.publisher = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-SVC",
            ten_nha_xuat_ban="NXB Dịch vụ",
        )
        cls.author = TacGia.objects.create(
            ma_tac_gia="TG-SVC",
            ten_tac_gia="Tác giả Dịch vụ",
        )
        cls.category = TheLoai.objects.create(
            ma_the_loai="TL-SVC",
            ten_the_loai="Thể loại Dịch vụ",
        )

    def test_isbn_normalization_and_validation(self):
        self.assertEqual(normalize_isbn("978-0-306-40615-7"), "9780306406157")
        self.assertEqual(normalize_isbn("978 0 306 40615 7"), "9780306406157")
        self.assertEqual(normalize_isbn("0-8044-2957-x"), "080442957X")

        for valid in (
            "978-0-306-40615-7",
            "9780306406157",
            "978 0 306 40615 7",
            "0-306-40615-2",
            "0306406152",
            "0-8044-2957-x",
            "080442957X",
        ):
            with self.subTest(valid=valid):
                self.assertTrue(is_valid_isbn(valid))

        for invalid in (
            "",
            "   ",
            "---",
            "9780306406158",
            "030640615X",
            "123456789",
            "97803064061570",
            "978A306406157",
            "978.0.306.40615.7",
        ):
            with self.subTest(invalid=invalid):
                self.assertFalse(is_valid_isbn(invalid))

    def test_generate_next_book_code_ignores_non_matching_codes(self):
        self.assertEqual(generate_next_book_code(), "S000001")

        ignored_codes = (
            ("S01", "9780306406157"),
            ("S99", "0306406152"),
            ("S1234567", "080442957X"),
            ("s000050", "9780140449136"),
            ("BK-009", "9780262033848"),
            ("S00000A", "9780131103627"),
        )
        for code, isbn in ignored_codes:
            Sach.objects.create(
                ma_sach=code,
                isbn=isbn,
                ten_sach=f"Sách {code}",
                nam_xuat_ban=2024,
                gia_ban_hien_hanh=50000,
                nha_xuat_ban=self.publisher,
            )
        self.assertEqual(generate_next_book_code(), "S000001")

        Sach.objects.create(
            ma_sach="S000001",
            isbn="9780201633610",
            ten_sach="Sách chuẩn 1",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=50000,
            nha_xuat_ban=self.publisher,
        )
        self.assertEqual(generate_next_book_code(), "S000002")

        Sach.objects.create(
            ma_sach="S000042",
            isbn="9780132350884",
            ten_sach="Sách chuẩn 42",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=50000,
            nha_xuat_ban=self.publisher,
        )
        self.assertEqual(generate_next_book_code(), "S000043")

    def test_create_book_retries_on_primary_key_collision(self):
        existing = Sach.objects.create(
            ma_sach="S000001",
            isbn="9780131103627",
            ten_sach="Sách đã tồn tại",
            nam_xuat_ban=2023,
            gia_ban_hien_hanh=90000,
            nha_xuat_ban=self.publisher,
        )
        with patch(
            "apps.books.services.generate_next_book_code",
            side_effect=["S000001", "S000002"],
        ):
            created = create_book(
                ten_sach="Sách thêm đồng thời",
                isbn="0-306-40615-2",
                nam_xuat_ban=2024,
                gia_ban_hien_hanh=120000,
                mo_ta="Mô tả",
                nha_xuat_ban=self.publisher,
                authors=[self.author],
                categories=[self.category],
            )
        self.assertEqual(created.ma_sach, "S000002")
        self.assertEqual(created.isbn, "9780306406157")
        existing.refresh_from_db()
        self.assertEqual(existing.ten_sach, "Sách đã tồn tại")
        self.assertEqual(list(created.tac_gia.all()), [self.author])
        self.assertEqual(list(created.the_loai.all()), [self.category])

    def test_update_book_rechecks_discontinued_status_under_lock(self):
        other_publisher = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-SVC-2",
            ten_nha_xuat_ban="NXB Dịch vụ 2",
        )
        book = create_book(
            ten_sach="Sách kiểm tra khóa",
            isbn="9780306406157",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=95000,
            mo_ta="Mô tả ban đầu",
            nha_xuat_ban=self.publisher,
            authors=[self.author],
            categories=[self.category],
        )
        token = compute_book_identity_token(book.pk)

        with self.assertRaises(BookStaleError):
            update_book(
                book,
                ten_sach=book.ten_sach,
                isbn=book.isbn,
                nam_xuat_ban=book.nam_xuat_ban,
                gia_ban_hien_hanh=book.gia_ban_hien_hanh,
                mo_ta="Không lưu",
                nha_xuat_ban=self.publisher,
                authors=[self.author],
                categories=[self.category],
                expected_token=token,
                require_discontinued=True,
            )

        with self.assertRaises(ValueError):
            update_book(
                book,
                mo_ta="Thiếu trường khi đang kinh doanh",
                expected_token=token,
            )

        # Flip status in DB while caller still holds the in-memory active instance.
        Sach.objects.filter(pk=book.pk).update(
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        )
        with self.assertRaises(BookDiscontinuedEditError):
            update_book(
                book,
                ten_sach="Tên mới bị chặn",
                isbn=book.isbn,
                nam_xuat_ban=book.nam_xuat_ban,
                gia_ban_hien_hanh=book.gia_ban_hien_hanh,
                mo_ta="Không được lưu một phần",
                nha_xuat_ban=other_publisher,
                authors=[self.author],
                categories=[self.category],
                expected_token=token,
            )
        with self.assertRaises(BookDiscontinuedEditError):
            update_book(
                book,
                gia_ban_hien_hanh=999999,
                mo_ta="Không được lưu khi đổi một trường",
                expected_token=token,
            )
        book.refresh_from_db()
        self.assertEqual(book.ten_sach, "Sách kiểm tra khóa")
        self.assertEqual(book.gia_ban_hien_hanh, 95000)
        self.assertEqual(book.mo_ta, "Mô tả ban đầu")
        self.assertEqual(book.nha_xuat_ban_id, self.publisher.pk)

        updated = update_book(
            book,
            ten_sach=book.ten_sach,
            isbn="978-0-306-40615-7",
            nam_xuat_ban=book.nam_xuat_ban,
            gia_ban_hien_hanh=book.gia_ban_hien_hanh,
            mo_ta="Chỉ đổi mô tả",
            nha_xuat_ban=self.publisher,
            authors=[self.author],
            categories=[self.category],
            expected_token=token,
        )
        self.assertEqual(updated.mo_ta, "Chỉ đổi mô tả")
        self.assertEqual(updated.isbn, "9780306406157")

        updated_omitted = update_book(
            book,
            mo_ta="Cập nhật mô tả khi bỏ trống trường khóa",
            expected_token=token,
            require_discontinued=True,
        )
        self.assertEqual(
            updated_omitted.mo_ta, "Cập nhật mô tả khi bỏ trống trường khóa"
        )
        self.assertEqual(updated_omitted.ten_sach, "Sách kiểm tra khóa")
        self.assertEqual(updated_omitted.nha_xuat_ban_id, self.publisher.pk)
        self.assertEqual(list(updated_omitted.tac_gia.all()), [self.author])
        self.assertEqual(list(updated_omitted.the_loai.all()), [self.category])

    def test_get_delete_blockers_ignores_m2m_links_and_detects_other_models(self):
        book = Sach.objects.create(
            ma_sach="S000010",
            isbn="9780306406157",
            ten_sach="Sách kiểm tra ràng buộc",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=85000,
            nha_xuat_ban=self.publisher,
        )
        book.tac_gia.add(self.author)
        book.the_loai.add(self.category)
        self.assertEqual(get_delete_blockers(book), [])

        class FakeManager:
            def filter(self, **kwargs):
                return SimpleNamespace(exists=lambda: kwargs.get("sach") == book)

        class FakeModel:
            _base_manager = FakeManager()
            _meta = SimpleNamespace(verbose_name_plural="tồn kho", db_table="ton_kho")

        fake_relation = SimpleNamespace(
            many_to_many=False,
            related_model=FakeModel,
            field=SimpleNamespace(name="sach"),
        )
        original_relations = Sach._meta.related_objects
        with patch.dict(
            Sach._meta.__dict__,
            {"related_objects": original_relations + (fake_relation,)},
        ):
            self.assertEqual(get_delete_blockers(book), ["tồn kho"])

    def test_get_delete_blockers_checks_reverse_m2m_relations_without_duplicates(self):
        book = Sach.objects.create(
            ma_sach="S000011",
            isbn="0306406152",
            ten_sach="Sách kiểm tra M2M",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=95000,
            nha_xuat_ban=self.publisher,
        )

        class AutoThrough:
            pass

        class ExplicitThrough:
            _base_manager = SimpleNamespace(
                filter=lambda **kwargs: SimpleNamespace(exists=lambda: kwargs.get("sach") == book)
            )
            _meta = SimpleNamespace(
                verbose_name_plural="chi tiết khuyến mãi",
                db_table="chi_tiet_khuyen_mai",
            )

        class PromotionAuto:
            _base_manager = SimpleNamespace(
                filter=lambda **kwargs: SimpleNamespace(exists=lambda: kwargs.get("books") == book)
            )
            _meta = SimpleNamespace(
                verbose_name_plural="chương trình khuyến mãi",
                db_table="khuyen_mai",
            )

        class PromotionExplicit:
            _base_manager = SimpleNamespace(
                filter=lambda **kwargs: SimpleNamespace(exists=lambda: kwargs.get("books") == book)
            )
            _meta = SimpleNamespace(
                verbose_name_plural="khuyến mãi tường minh",
                db_table="khuyen_mai_tuong_minh",
            )

        class OwnLinkModel:
            _base_manager = SimpleNamespace(
                filter=lambda **kwargs: SimpleNamespace(exists=lambda: True)
            )
            _meta = SimpleNamespace(verbose_name_plural="tác giả", db_table="tac_gia")

        auto_m2m_rel = SimpleNamespace(
            many_to_many=True,
            through=AutoThrough,
            related_model=PromotionAuto,
            field=SimpleNamespace(name="books"),
        )
        explicit_fk_rel = SimpleNamespace(
            many_to_many=False,
            related_model=ExplicitThrough,
            field=SimpleNamespace(name="sach"),
        )
        explicit_m2m_rel = SimpleNamespace(
            many_to_many=True,
            through=ExplicitThrough,
            related_model=PromotionExplicit,
            field=SimpleNamespace(name="books"),
        )
        own_m2m_rel = SimpleNamespace(
            many_to_many=True,
            through=SachTacGia,
            related_model=OwnLinkModel,
            field=SimpleNamespace(name="danh_sach_sach"),
        )
        original_relations = Sach._meta.related_objects
        with patch.dict(
            Sach._meta.__dict__,
            {
                "related_objects": original_relations
                + (auto_m2m_rel, explicit_fk_rel, explicit_m2m_rel, own_m2m_rel)
            },
        ):
            self.assertEqual(
                get_delete_blockers(book),
                ["chi tiết khuyến mãi", "chương trình khuyến mãi"],
            )


class BookManagementViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        def make_user(username, roles=(), is_superuser=False):
            if is_superuser:
                user = User.objects.create_superuser(
                    username=username,
                    email=f"{username}@example.com",
                    password="Password@123",
                )
            else:
                user = User.objects.create_user(
                    username=username,
                    password="Password@123",
                )
            for role in roles:
                user.groups.add(Group.objects.get(name=role))
            return user

        cls.admin_user = make_user("mg_admin", roles=(ADMIN,))
        cls.inv_user = make_user("mg_inv", roles=(INVENTORY,))
        cls.sales_user = make_user("mg_sales", roles=(SALES,))
        cls.super_user = make_user("mg_super", is_superuser=True)
        cls.no_role_user = make_user("mg_none")

        cls.nxb_active = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-A",
            ten_nha_xuat_ban="NXB Trẻ",
        )
        cls.nxb_active_2 = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-B",
            ten_nha_xuat_ban="NXB Kim Đồng",
        )
        cls.nxb_inactive_linked = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-OLD1",
            ten_nha_xuat_ban="NXB Cũ Đang Gắn",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )
        cls.nxb_inactive_other = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-OLD2",
            ten_nha_xuat_ban="NXB Cũ Khác",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )

        cls.tg_active = TacGia.objects.create(
            ma_tac_gia="TG-A",
            ten_tac_gia="Nguyễn Nhật Ánh",
        )
        cls.tg_active_2 = TacGia.objects.create(
            ma_tac_gia="TG-B",
            ten_tac_gia="Nam Cao",
        )
        cls.tg_inactive_linked = TacGia.objects.create(
            ma_tac_gia="TG-OLD1",
            ten_tac_gia="Tác giả Cũ Đang Gắn",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )
        cls.tg_inactive_other = TacGia.objects.create(
            ma_tac_gia="TG-OLD2",
            ten_tac_gia="Tác giả Cũ Khác",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )

        cls.tl_active = TheLoai.objects.create(
            ma_the_loai="TL-A",
            ten_the_loai="Văn học",
        )
        cls.tl_active_2 = TheLoai.objects.create(
            ma_the_loai="TL-B",
            ten_the_loai="Kỹ năng",
        )
        cls.tl_inactive_linked = TheLoai.objects.create(
            ma_the_loai="TL-OLD1",
            ten_the_loai="Thể loại Cũ Đang Gắn",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )
        cls.tl_inactive_other = TheLoai.objects.create(
            ma_the_loai="TL-OLD2",
            ten_the_loai="Thể loại Cũ Khác",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )

        cls.book_active = Sach.objects.create(
            ma_sach="S01",
            isbn="9780140449136",
            ten_sach="Mắt biếc",
            nam_xuat_ban=2022,
            gia_ban_hien_hanh=110000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
            mo_ta="Ấn bản bìa mềm.",
            nha_xuat_ban=cls.nxb_active,
        )
        cls.book_active.tac_gia.add(cls.tg_active)
        cls.book_active.the_loai.add(cls.tl_active)

        cls.book_stopped = Sach.objects.create(
            ma_sach="VH/2024/01",
            isbn="9780262033848",
            ten_sach="Sách ngừng bán",
            nam_xuat_ban=2020,
            gia_ban_hien_hanh=180000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            mo_ta="Ngừng phát hành.",
            nha_xuat_ban=cls.nxb_inactive_linked,
        )
        cls.book_stopped.tac_gia.add(cls.tg_inactive_linked)
        cls.book_stopped.the_loai.add(cls.tl_inactive_linked)

    def _valid_payload(self, **overrides):
        data = {
            "ten_sach": "Sách mới hợp lệ",
            "isbn": "978-0-306-40615-7",
            "nam_xuat_ban": "2024",
            "gia_ban_hien_hanh": "95000",
            "tac_gia": [self.tg_active.pk],
            "the_loai": [self.tl_active.pk],
            "nha_xuat_ban": self.nxb_active.pk,
            "mo_ta": "Ghi chú ngắn.",
        }
        data.update(overrides)
        return data

    def _management_urls(self, ma_sach="S01"):
        return (
            reverse("books:manage_list"),
            reverse("books:create"),
            reverse("books:update", kwargs={"ma_sach": ma_sach}),
            reverse("books:discontinue", kwargs={"ma_sach": ma_sach}),
            reverse("books:delete", kwargs={"ma_sach": ma_sach}),
        )

    def test_management_urls_resolve_before_detail_catch_all(self):
        cases = (
            ("/books/manage/", book_views.book_manage_list, {}),
            ("/books/manage/add/", book_views.book_create, {}),
            ("/books/manage/S01/edit/", book_views.book_update, {"ma_sach": "S01"}),
            (
                "/books/manage/VH/2024/01/edit/",
                book_views.book_update,
                {"ma_sach": "VH/2024/01"},
            ),
            (
                "/books/manage/VH/2024/01/discontinue/",
                book_views.book_discontinue,
                {"ma_sach": "VH/2024/01"},
            ),
            (
                "/books/manage/VH/2024/01/delete/",
                book_views.book_delete,
                {"ma_sach": "VH/2024/01"},
            ),
            ("/books/VH/2024/01/", book_views.book_detail, {"ma_sach": "VH/2024/01"}),
        )
        for path, expected_view, expected_kwargs in cases:
            with self.subTest(path=path):
                match = resolve(path)
                self.assertEqual(match.func, expected_view)
                self.assertEqual(match.kwargs, expected_kwargs)

    def test_anonymous_redirected_to_login_for_get_and_post(self):
        login_url = reverse("login")
        for url in self._management_urls():
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    res = getattr(self.client, method)(url)
                    self.assertRedirects(
                        res,
                        f"{login_url}?next={url}",
                        fetch_redirect_response=False,
                    )

    def test_sales_and_no_role_receive_403_for_get_and_post(self):
        for user in (self.sales_user, self.no_role_user):
            self.client.force_login(user)
            for url in self._management_urls():
                for method in ("get", "post"):
                    with self.subTest(user=user.username, url=url, method=method):
                        res = getattr(self.client, method)(url)
                        self.assertEqual(res.status_code, 403)
        self.assertTrue(Sach.objects.filter(pk=self.book_active.pk).exists())

    def test_inventory_cannot_access_or_post_delete(self):
        self.client.force_login(self.inv_user)
        delete_url = reverse("books:delete", kwargs={"ma_sach": self.book_active.pk})
        self.assertEqual(self.client.get(delete_url).status_code, 403)
        self.assertEqual(self.client.post(delete_url).status_code, 403)
        self.assertTrue(Sach.objects.filter(pk=self.book_active.pk).exists())
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_unsupported_http_methods_return_405(self):
        self.client.force_login(self.admin_user)
        self.assertEqual(self.client.post(reverse("books:manage_list")).status_code, 405)
        for url in self._management_urls()[1:]:
            self.assertEqual(self.client.put(url).status_code, 405)
            self.assertEqual(self.client.delete(url).status_code, 405)

    def test_csrf_required_on_all_management_posts(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.admin_user)
        for url in self._management_urls()[1:]:
            with self.subTest(url=url):
                res = csrf_client.post(url, {})
                self.assertEqual(res.status_code, 403)

    def test_list_page_columns_filters_and_actions_only_on_detail(self):
        self.client.force_login(self.admin_user)
        res = self.client.get(reverse("books:manage_list"))
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(res, "books/book_manage_list.html")
        for expected in (
            ">Sách</th>",
            ">Thể loại</th>",
            ">Giá bán</th>",
            ">Tồn</th>",
            ">Trạng thái</th>",
            "Thêm sách",
            "Mắt biếc",
            self.book_active.pk,
            self.tg_active.ten_tac_gia,
            "110.000 ₫",
            '<span class="badge badge--dot badge--danger">Hết hàng</span>',
            "Sách ngừng bán",
            '<span class="badge badge--dot badge--neutral">Ngừng kinh doanh</span>',
        ):
            self.assertContains(res, expected)

        # Publisher is omitted from the manage table (kept on detail) and
        # row actions are not shown in the list; they live on the detail page.
        self.assertNotContains(res, ">NXB</th>")
        self.assertNotContains(res, ">Thao tác<")
        action_urls = [
            reverse(name, kwargs={"ma_sach": self.book_active.pk})
            for name in ("books:update", "books:discontinue", "books:delete")
        ]
        for url in action_urls:
            self.assertNotContains(res, url)

        active_row = next(
            row
            for row in res.context["book_rows"]
            if row["ma_sach"] == self.book_active.pk
        )
        self.assertContains(
            res,
            f'href="{active_row["detail_url"]}" class="book-table__link book-table__title"',
            html=False,
        )
        detail_res = self.client.get(active_row["detail_url"])
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, "NXB Trẻ")
        for url in action_urls:
            self.assertContains(detail_res, url)

        filtered = self.client.get(
            reverse("books:manage_list"),
            {"q": "mat biec", "the_loai": self.tl_active.pk, "gia_den": "120000"},
        )
        self.assertEqual(
            [row["ma_sach"] for row in filtered.context["book_rows"]],
            [self.book_active.pk],
        )

        self.client.force_login(self.inv_user)
        inv_res = self.client.get(reverse("books:manage_list"))
        self.assertEqual(inv_res.status_code, 200)
        self.assertContains(inv_res, "Thêm sách")
        self.assertNotContains(
            inv_res,
            reverse("books:delete", kwargs={"ma_sach": self.book_active.pk}),
        )

    def test_create_book_success_for_admin_and_inventory(self):
        self.client.force_login(self.admin_user)
        get_res = self.client.get(reverse("books:create"))
        self.assertEqual(get_res.status_code, 200)
        self.assertContains(get_res, "Số lượng tồn")
        stock_match = re.search(
            r"<dt[^>]*>Số lượng tồn</dt>\s*<dd[^>]*>(.*?)</dd>",
            get_res.content.decode("utf-8"),
            re.DOTALL,
        )
        self.assertIsNotNone(stock_match)
        self.assertIn("0", stock_match.group(1))
        self.assertNotIn("—", stock_match.group(1))

        post_res = self.client.post(
            reverse("books:create"),
            self._valid_payload(
                ten_sach="  Đất rừng phương Nam  ",
                isbn="978-0-306-40615-7",
                tac_gia=[self.tg_active.pk, self.tg_active_2.pk],
                the_loai=[self.tl_active.pk, self.tl_active_2.pk],
            ),
            follow=True,
        )
        created = Sach.objects.get(isbn="9780306406157")
        self.assertEqual(created.ma_sach, "S000001")
        self.assertEqual(created.ten_sach, "Đất rừng phương Nam")
        self.assertEqual(
            created.trang_thai_kinh_doanh, TrangThaiKinhDoanh.DANG_KINH_DOANH
        )
        self.assertEqual(
            set(created.tac_gia.values_list("pk", flat=True)),
            {self.tg_active.pk, self.tg_active_2.pk},
        )
        self.assertEqual(
            set(created.the_loai.values_list("pk", flat=True)),
            {self.tl_active.pk, self.tl_active_2.pk},
        )
        self.assertRedirects(
            post_res,
            reverse("books:detail", kwargs={"ma_sach": "S000001"}) + "?source=manage",
        )
        self.assertContains(post_res, "Thêm sách thành công")

        self.client.force_login(self.inv_user)
        inv_res = self.client.post(
            reverse("books:create"),
            self._valid_payload(ten_sach="Sách ISBN-10", isbn="0-306-40615-2"),
        )
        self.assertContains(inv_res, "ISBN đã tồn tại")
        inv_res = self.client.post(reverse("books:create"), self._valid_payload(ten_sach="Sách ISBN-10", isbn="0-8044-2957-X"))
        created_10 = Sach.objects.get(isbn="9780804429573")
        self.assertEqual(created_10.ma_sach, "S000002")
        self.assertRedirects(
            inv_res,
            reverse("books:detail", kwargs={"ma_sach": "S000002"}) + "?source=manage",
            fetch_redirect_response=False,
        )

    def test_create_book_validation_rules(self):
        self.client.force_login(self.admin_user)
        next_year = str(timezone.localdate().year + 1)
        initial_count = Sach.objects.count()
        invalid_cases = [
            ({"ten_sach": ""}, "ten_sach"),
            ({"ten_sach": "    "}, "ten_sach"),
            ({"ten_sach": "A" * 256}, "ten_sach"),
            ({"isbn": ""}, "isbn"),
            ({"isbn": "   "}, "isbn"),
            ({"isbn": "---"}, "isbn"),
            ({"isbn": "9780306406158"}, "isbn"),
            ({"isbn": "030640615X"}, "isbn"),
            ({"isbn": "978-0-14-044913-6"}, "isbn"),
            ({"gia_ban_hien_hanh": ""}, "gia_ban_hien_hanh"),
            ({"gia_ban_hien_hanh": "0"}, "gia_ban_hien_hanh"),
            ({"gia_ban_hien_hanh": "-5000"}, "gia_ban_hien_hanh"),
            ({"gia_ban_hien_hanh": "50000.0"}, "gia_ban_hien_hanh"),
            ({"gia_ban_hien_hanh": "50000.5"}, "gia_ban_hien_hanh"),
            ({"gia_ban_hien_hanh": "abc"}, "gia_ban_hien_hanh"),
            ({"nam_xuat_ban": ""}, "nam_xuat_ban"),
            ({"nam_xuat_ban": "0"}, "nam_xuat_ban"),
            ({"nam_xuat_ban": "-2020"}, "nam_xuat_ban"),
            ({"nam_xuat_ban": "2024.0"}, "nam_xuat_ban"),
            ({"nam_xuat_ban": "2024.5"}, "nam_xuat_ban"),
            ({"nam_xuat_ban": "10000"}, "nam_xuat_ban"),
            ({"nam_xuat_ban": "02024"}, "nam_xuat_ban"),
            ({"nam_xuat_ban": next_year}, "nam_xuat_ban"),
            ({"tac_gia": []}, "tac_gia"),
            ({"the_loai": []}, "the_loai"),
            ({"nha_xuat_ban": ""}, "nha_xuat_ban"),
            ({"tac_gia": ["NO-SUCH"]}, "tac_gia"),
            ({"the_loai": ["NO-SUCH"]}, "the_loai"),
            ({"nha_xuat_ban": "NO-SUCH"}, "nha_xuat_ban"),
        ]
        for overrides, error_field in invalid_cases:
            with self.subTest(overrides=overrides):
                res = self.client.post(
                    reverse("books:create"), self._valid_payload(**overrides)
                )
                self.assertEqual(res.status_code, 200)
                self.assertIn(error_field, res.context["form"].errors)
                if overrides[error_field] in ("NO-SUCH", ["NO-SUCH"]):
                    error_text = " ".join(res.context["form"].errors[error_field])
                    self.assertIn("không tồn tại", error_text)
                    self.assertNotIn("danh mục đã ngừng sử dụng", error_text)
        self.assertEqual(Sach.objects.count(), initial_count)

    def test_inactive_catalog_rules_on_add_and_update(self):
        self.client.force_login(self.admin_user)
        add_get = self.client.get(reverse("books:create"))
        self.assertNotContains(add_get, self.tg_inactive_linked.ten_tac_gia)
        self.assertNotContains(add_get, self.tl_inactive_linked.ten_the_loai)
        self.assertNotContains(add_get, self.nxb_inactive_linked.ten_nha_xuat_ban)

        for field, value in (
            ("tac_gia", [self.tg_inactive_linked.pk]),
            ("the_loai", [self.tl_inactive_linked.pk]),
            ("nha_xuat_ban", self.nxb_inactive_linked.pk),
        ):
            with self.subTest(mode="add", field=field):
                res = self.client.post(
                    reverse("books:create"), self._valid_payload(**{field: value})
                )
                self.assertEqual(res.status_code, 200)
                error_text = " ".join(res.context["form"].errors[field])
                self.assertIn("danh mục đã ngừng sử dụng", error_text)

        active_with_inactive = Sach.objects.create(
            ma_sach="S-INACT",
            isbn="9780131103627",
            ten_sach="Sách đang bán gắn danh mục cũ",
            nam_xuat_ban=2020,
            gia_ban_hien_hanh=180000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
            mo_ta="Đang bán.",
            nha_xuat_ban=self.nxb_inactive_linked,
        )
        active_with_inactive.tac_gia.add(self.tg_inactive_linked)
        active_with_inactive.the_loai.add(self.tl_inactive_linked)

        edit_url = reverse("books:update", kwargs={"ma_sach": active_with_inactive.pk})
        edit_get = self.client.get(edit_url)
        self.assertContains(edit_get, f"{self.tg_inactive_linked.ten_tac_gia} (Ngừng sử dụng)")
        self.assertContains(edit_get, f"{self.tl_inactive_linked.ten_the_loai} (Ngừng sử dụng)")
        self.assertContains(edit_get, f"{self.nxb_inactive_linked.ten_nha_xuat_ban} (Ngừng sử dụng)")
        self.assertEqual(
            edit_get.context["form"]["tac_gia"].value(), [self.tg_inactive_linked.pk]
        )
        self.assertEqual(
            edit_get.context["form"]["the_loai"].value(), [self.tl_inactive_linked.pk]
        )
        self.assertEqual(
            edit_get.context["form"]["nha_xuat_ban"].value(),
            self.nxb_inactive_linked.pk,
        )
        self.assertNotContains(edit_get, self.tg_inactive_other.ten_tac_gia)
        self.assertNotContains(edit_get, self.tl_inactive_other.ten_the_loai)
        self.assertNotContains(edit_get, self.nxb_inactive_other.ten_nha_xuat_ban)

        edit_token = edit_get.context["form"]["book_token"].value()
        for field, value in (
            ("tac_gia", [self.tg_inactive_linked.pk, self.tg_inactive_other.pk]),
            ("the_loai", [self.tl_inactive_linked.pk, self.tl_inactive_other.pk]),
            ("nha_xuat_ban", self.nxb_inactive_other.pk),
        ):
            with self.subTest(mode="update_new_inactive", field=field):
                payload = self._valid_payload(
                    book_token=edit_token,
                    isbn=active_with_inactive.isbn,
                    tac_gia=[self.tg_inactive_linked.pk],
                    the_loai=[self.tl_inactive_linked.pk],
                    nha_xuat_ban=self.nxb_inactive_linked.pk,
                )
                payload[field] = value
                res = self.client.post(edit_url, payload)
                self.assertEqual(res.status_code, 200)
                error_text = " ".join(res.context["form"].errors[field])
                self.assertIn("danh mục đã ngừng sử dụng", error_text)

        keep_res = self.client.post(
            edit_url,
            self._valid_payload(
                book_token=edit_token,
                ten_sach="Giữ danh mục cũ",
                isbn=active_with_inactive.isbn,
                tac_gia=[self.tg_inactive_linked.pk, self.tg_active.pk],
                the_loai=[self.tl_inactive_linked.pk],
                nha_xuat_ban=self.nxb_inactive_linked.pk,
            ),
            follow=True,
        )
        self.assertRedirects(
            keep_res,
            reverse("books:detail", kwargs={"ma_sach": active_with_inactive.pk})
            + "?source=manage",
        )
        self.assertContains(keep_res, "Cập nhật sách thành công")
        active_with_inactive.refresh_from_db()
        self.assertEqual(active_with_inactive.ten_sach, "Giữ danh mục cũ")
        self.assertEqual(active_with_inactive.nha_xuat_ban_id, self.nxb_inactive_linked.pk)

        stopped_get = self.client.get(
            reverse("books:update", kwargs={"ma_sach": self.book_stopped.pk})
        )
        self.assertContains(stopped_get, f"{self.tg_inactive_linked.ten_tac_gia} (Ngừng sử dụng)")
        self.assertContains(stopped_get, f"{self.tl_inactive_linked.ten_the_loai} (Ngừng sử dụng)")
        self.assertContains(stopped_get, f"{self.nxb_inactive_linked.ten_nha_xuat_ban} (Ngừng sử dụng)")
        self.assertNotContains(stopped_get, self.tg_inactive_other.ten_tac_gia)
        self.assertNotContains(stopped_get, self.tl_inactive_other.ten_the_loai)
        self.assertNotContains(stopped_get, self.nxb_inactive_other.ten_nha_xuat_ban)

    def test_update_active_book_and_duplicate_isbn_check(self):
        self.client.force_login(self.inv_user)
        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        get_res = self.client.get(edit_url)
        self.assertEqual(get_res.status_code, 200)
        self.assertNotContains(get_res, "Sách đã ngừng kinh doanh: chỉ được cập nhật mô tả.")
        for field_name in (*DISCONTINUED_LOCKED_FIELDS, "mo_ta"):
            self.assertFalse(get_res.context["form"].fields[field_name].disabled)
        active_token = compute_book_identity_token(self.book_active.pk)

        dup_res = self.client.post(
            edit_url,
            self._valid_payload(book_token=active_token, isbn="978-0-262-03384-8"),
        )
        self.assertEqual(dup_res.status_code, 200)
        self.assertIn("isbn", dup_res.context["form"].errors)

        ok_res = self.client.post(
            edit_url,
            self._valid_payload(
                book_token=active_token,
                ma_sach="HACKED",
                ten_sach="Mắt biếc (Tái bản)",
                isbn="978-0-14-044913-6",
                nam_xuat_ban="2025",
                gia_ban_hien_hanh="135000",
                nha_xuat_ban=self.nxb_active_2.pk,
                tac_gia=[self.tg_active_2.pk],
                the_loai=[self.tl_active_2.pk],
                mo_ta="Bản đặc biệt.",
            ),
            follow=True,
        )
        self.assertRedirects(
            ok_res,
            reverse("books:detail", kwargs={"ma_sach": self.book_active.pk})
            + "?source=manage",
        )
        self.assertContains(ok_res, "Cập nhật sách thành công")
        self.book_active.refresh_from_db()
        self.assertEqual(self.book_active.ma_sach, "S01")
        self.assertEqual(self.book_active.ten_sach, "Mắt biếc (Tái bản)")
        self.assertEqual(self.book_active.gia_ban_hien_hanh, 135000)
        self.assertEqual(self.book_active.nam_xuat_ban, 2025)
        self.assertEqual(self.book_active.nha_xuat_ban_id, self.nxb_active_2.pk)

    def test_update_discontinued_book_locks_non_description_fields_in_ui_and_crafted_post(
        self,
    ):
        self.client.force_login(self.admin_user)
        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_stopped.pk})
        detail_url = (
            reverse("books:detail", kwargs={"ma_sach": self.book_stopped.pk})
            + "?source=manage"
        )
        get_res = self.client.get(edit_url)
        self.assertEqual(get_res.status_code, 200)
        form = get_res.context["form"]
        for field_name in DISCONTINUED_LOCKED_FIELDS:
            self.assertTrue(form.fields[field_name].disabled, field_name)
            self.assertFalse(form.fields[field_name].required, field_name)
        self.assertFalse(form.fields["mo_ta"].disabled)
        self.assertContains(
            get_res, "Sách đã ngừng kinh doanh: chỉ được cập nhật mô tả."
        )
        stock_match = re.search(
            r"<dt[^>]*>Số lượng tồn</dt>\s*<dd[^>]*>(.*?)</dd>",
            get_res.content.decode("utf-8"),
            re.DOTALL,
        )
        self.assertIsNotNone(stock_match)
        self.assertIn("0", stock_match.group(1))
        self.assertNotIn("—", stock_match.group(1))
        self.assertNotContains(get_res, "data-picker-add")
        self.assertNotContains(get_res, "data-picker-remove")
        self.assertNotContains(get_res, "data-picker-template")
        self.assertNotContains(get_res, "Thêm tác giả")
        self.assertNotContains(get_res, "Thêm thể loại")

        class _ControlParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.controls = {}

            def handle_starttag(self, tag, attrs):
                if tag in ("input", "select", "textarea"):
                    attr_map = dict(attrs)
                    name = attr_map.get("name")
                    if name:
                        self.controls.setdefault(name, []).append(attr_map)

        parser = _ControlParser()
        parser.feed(get_res.content.decode("utf-8"))
        for field_name in DISCONTINUED_LOCKED_FIELDS:
            self.assertTrue(parser.controls.get(field_name), field_name)
            for ctrl in parser.controls[field_name]:
                self.assertIn("disabled", ctrl, field_name)
        self.assertNotIn("disabled", parser.controls["mo_ta"][0])

        token = form["book_token"].value()
        self.assertNotIn("form_status", form.fields)

        # Normal discontinued edit submit: locked fields absent from POST.
        desc_only_res = self.client.post(
            edit_url,
            {
                "book_token": token,
                "mo_ta": "  Cập nhật mô tả hợp lệ.  ",
            },
            follow=True,
        )
        self.assertRedirects(desc_only_res, detail_url)
        self.assertContains(desc_only_res, "Cập nhật sách thành công")
        self.book_stopped.refresh_from_db()
        self.assertEqual(self.book_stopped.mo_ta, "Cập nhật mô tả hợp lệ.")

        # Clearing description remains allowed when locked fields are absent.
        clear_desc_res = self.client.post(
            edit_url,
            {"book_token": token, "mo_ta": ""},
            follow=True,
        )
        self.assertRedirects(clear_desc_res, detail_url)
        self.book_stopped.refresh_from_db()
        self.assertEqual(self.book_stopped.mo_ta, "")

        # Submitting locked fields equal to stored (normalized) values saves description only.
        matching_res = self.client.post(
            edit_url,
            {
                "book_token": token,
                "ten_sach": "  Sách ngừng bán  ",
                "isbn": "978-0-262-03384-8",
                "nam_xuat_ban": "2020",
                "gia_ban_hien_hanh": "180000",
                "tac_gia": [self.tg_inactive_linked.pk],
                "the_loai": [self.tl_inactive_linked.pk],
                "nha_xuat_ban": self.nxb_inactive_linked.pk,
                "mo_ta": "Mô tả giữ nguyên trường khóa.",
            },
            follow=True,
        )
        self.assertRedirects(matching_res, detail_url)
        self.assertContains(matching_res, "Cập nhật sách thành công")
        self.book_stopped.refresh_from_db()
        self.assertEqual(self.book_stopped.mo_ta, "Mô tả giữ nguyên trường khóa.")

        # Crafted POSTs carrying modified locked values are refused without saving anything.
        crafted_cases = (
            (
                "all_fields_without_status",
                {
                    "book_token": token,
                    "ten_sach": "Sách ngừng bán (bị sửa trái phép)",
                    "isbn": "9780306406157",
                    "nam_xuat_ban": "2024",
                    "gia_ban_hien_hanh": "999999",
                    "trang_thai_kinh_doanh": TrangThaiKinhDoanh.DANG_KINH_DOANH,
                    "tac_gia": [self.tg_active.pk, self.tg_active_2.pk],
                    "the_loai": [self.tl_active.pk],
                    "nha_xuat_ban": self.nxb_active.pk,
                    "mo_ta": "Không được lưu.",
                },
            ),
            (
                "all_fields_with_discontinued_status",
                {
                    "book_token": token,
                    "form_status": TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                    "ten_sach": "Sách ngừng bán (bị sửa trái phép)",
                    "isbn": "9780306406157",
                    "nam_xuat_ban": "2024",
                    "gia_ban_hien_hanh": "999999",
                    "tac_gia": [self.tg_active.pk],
                    "the_loai": [self.tl_active.pk],
                    "nha_xuat_ban": self.nxb_active.pk,
                    "mo_ta": "Không được lưu.",
                },
            ),
            (
                "partial_price_only",
                {
                    "book_token": token,
                    "gia_ban_hien_hanh": "999999",
                    "mo_ta": "Không được lưu.",
                },
            ),
            (
                "partial_author_only",
                {
                    "book_token": token,
                    "tac_gia": [self.tg_active.pk],
                    "mo_ta": "Không được lưu.",
                },
            ),
        )
        for case_name, payload in crafted_cases:
            with self.subTest(case=case_name):
                post_res = self.client.post(edit_url, payload)
                self.assertEqual(post_res.status_code, 200)
                self.assertContains(post_res, BOOK_DISCONTINUED_EDIT_MESSAGE)
                self.assertTrue(post_res.context["form"].is_discontinued_edit)
                self.book_stopped.refresh_from_db()
                self.assertEqual(
                    self.book_stopped.mo_ta, "Mô tả giữ nguyên trường khóa."
                )
                self.assertEqual(self.book_stopped.ten_sach, "Sách ngừng bán")
                self.assertEqual(self.book_stopped.isbn, "9780262033848")
                self.assertEqual(self.book_stopped.nam_xuat_ban, 2020)
                self.assertEqual(self.book_stopped.gia_ban_hien_hanh, 180000)
                self.assertEqual(
                    self.book_stopped.nha_xuat_ban_id, self.nxb_inactive_linked.pk
                )
                self.assertEqual(
                    list(self.book_stopped.tac_gia.values_list("pk", flat=True)),
                    [self.tg_inactive_linked.pk],
                )
                self.assertEqual(
                    list(self.book_stopped.the_loai.values_list("pk", flat=True)),
                    [self.tl_inactive_linked.pk],
                )
                self.assertEqual(
                    self.book_stopped.trang_thai_kinh_doanh,
                    TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
                )

    def test_update_discontinued_book_allows_description_when_stored_data_is_invalid(
        self,
    ):
        self.client.force_login(self.inv_user)
        future_year = timezone.localdate().year + 5
        legacy_book = Sach.objects.create(
            ma_sach="S-LEGACY",
            isbn="9780306406158",  # invalid ISBN-13 check digit
            ten_sach="Sách dữ liệu cũ",
            nam_xuat_ban=future_year,
            gia_ban_hien_hanh=75000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            mo_ta="Mô tả cũ",
            nha_xuat_ban=self.nxb_inactive_linked,
        )
        # Intentionally leave zero authors and link an inactive category.
        legacy_book.the_loai.add(self.tl_inactive_linked)

        edit_url = reverse("books:update", kwargs={"ma_sach": legacy_book.pk})
        detail_url = (
            reverse("books:detail", kwargs={"ma_sach": legacy_book.pk})
            + "?source=manage"
        )
        get_res = self.client.get(edit_url)
        self.assertEqual(get_res.status_code, 200)
        self.assertContains(get_res, "9780306406158")
        self.assertContains(get_res, str(future_year))

        legacy_token = get_res.context["form"]["book_token"].value()
        post_res = self.client.post(
            edit_url,
            {
                "book_token": legacy_token,
                "mo_ta": "Bổ sung ghi chú lưu trữ.",
            },
            follow=True,
        )
        self.assertRedirects(post_res, detail_url)
        self.assertContains(post_res, "Cập nhật sách thành công")
        legacy_book.refresh_from_db()
        self.assertEqual(legacy_book.mo_ta, "Bổ sung ghi chú lưu trữ.")

        matching_legacy_res = self.client.post(
            edit_url,
            {
                "book_token": legacy_token,
                "ten_sach": "Sách dữ liệu cũ",
                "isbn": "9780306406158",
                "nam_xuat_ban": str(future_year),
                "gia_ban_hien_hanh": "75000",
                "nha_xuat_ban": self.nxb_inactive_linked.pk,
                "tac_gia": [""],
                "the_loai": [self.tl_inactive_linked.pk],
                "mo_ta": "Ghi chú lần hai.",
            },
            follow=True,
        )
        self.assertRedirects(matching_legacy_res, detail_url)
        legacy_book.refresh_from_db()
        self.assertEqual(legacy_book.mo_ta, "Ghi chú lần hai.")
        self.assertEqual(legacy_book.isbn, "9780306406158")
        self.assertEqual(legacy_book.nam_xuat_ban, future_year)
        self.assertEqual(legacy_book.nha_xuat_ban_id, self.nxb_inactive_linked.pk)
        self.assertEqual(list(legacy_book.tac_gia.values_list("pk", flat=True)), [])
        self.assertEqual(
            list(legacy_book.the_loai.values_list("pk", flat=True)),
            [self.tl_inactive_linked.pk],
        )

    def test_stale_active_edit_after_discontinue_rejects_locked_changes_and_allows_description_only(
        self,
    ):
        self.client.force_login(self.admin_user)
        self.book_active.tac_gia.set([self.tg_active, self.tg_active_2])
        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        detail_url = (
            reverse("books:detail", kwargs={"ma_sach": self.book_active.pk})
            + "?source=manage"
        )

        # Open form while book is active (no client-side form_status field required).
        open_res = self.client.get(edit_url)
        self.assertEqual(open_res.status_code, 200)
        stale_token = open_res.context["form"]["book_token"].value()

        def base_stale_payload(**overrides):
            data = {
                "book_token": stale_token,
                "ten_sach": self.book_active.ten_sach,
                "isbn": self.book_active.isbn,
                "nam_xuat_ban": str(self.book_active.nam_xuat_ban),
                "gia_ban_hien_hanh": str(self.book_active.gia_ban_hien_hanh),
                "nha_xuat_ban": self.book_active.nha_xuat_ban_id,
                "tac_gia": [self.tg_active.pk, self.tg_active_2.pk],
                "the_loai": [self.tl_active.pk],
                "mo_ta": "Mô tả không được lưu",
            }
            data.update(overrides)
            return data

        # Another session discontinues the book before POST arrives.
        Sach.objects.filter(pk=self.book_active.pk).update(
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        )

        changed_cases = (
            ("ten_sach", "Mắt biếc (sửa trễ)"),
            ("isbn", "9780306406157"),
            ("nam_xuat_ban", "2023"),
            ("nam_xuat_ban_invalid", "abc"),
            ("gia_ban_hien_hanh", "150000"),
            ("gia_ban_hien_hanh_huge", "9" * 5000),
            ("nha_xuat_ban", self.nxb_active_2.pk),
            ("tac_gia", [self.tg_active_2.pk]),
            ("tac_gia_duplicate", [self.tg_active.pk, self.tg_active.pk]),
            ("the_loai", [self.tl_active_2.pk]),
        )
        for status_variant, extra in (
            ("without_form_status", {}),
            (
                "tampered_active_form_status",
                {"form_status": TrangThaiKinhDoanh.DANG_KINH_DOANH},
            ),
            (
                "tampered_stopped_form_status",
                {"form_status": TrangThaiKinhDoanh.NGUNG_KINH_DOANH},
            ),
        ):
            for case_name, value in changed_cases:
                field_name = (
                    case_name.split("_invalid")[0]
                    .split("_huge")[0]
                    .split("_duplicate")[0]
                )
                with self.subTest(
                    race="between_get_and_post",
                    status_variant=status_variant,
                    case=case_name,
                ):
                    res = self.client.post(
                        edit_url, base_stale_payload(**extra, **{field_name: value})
                    )
                    self.assertEqual(res.status_code, 200)
                    self.assertContains(res, BOOK_DISCONTINUED_EDIT_MESSAGE)
                    self.assertTrue(res.context["form"].is_discontinued_edit)
                    self.book_active.refresh_from_db()
                    self.assertEqual(self.book_active.ten_sach, "Mắt biếc")
                    self.assertEqual(self.book_active.isbn, "9780140449136")
                    self.assertEqual(self.book_active.nam_xuat_ban, 2022)
                    self.assertEqual(self.book_active.gia_ban_hien_hanh, 110000)
                    self.assertEqual(
                        self.book_active.nha_xuat_ban_id, self.nxb_active.pk
                    )
                    self.assertEqual(self.book_active.mo_ta, "Ấn bản bìa mềm.")
                    self.assertEqual(
                        set(self.book_active.tac_gia.values_list("pk", flat=True)),
                        {self.tg_active.pk, self.tg_active_2.pk},
                    )
                    self.assertEqual(
                        list(self.book_active.the_loai.values_list("pk", flat=True)),
                        [self.tl_active.pk],
                    )

        # Description-only stale active submission succeeds when normalized locked values match.
        desc_res = self.client.post(
            edit_url,
            base_stale_payload(
                ten_sach="  Mắt biếc  ",
                isbn="978-0-14-044913-6",
                tac_gia=[self.tg_active_2.pk, self.tg_active.pk],
                mo_ta="Mô tả cập nhật từ form cũ.",
            ),
            follow=True,
        )
        self.assertRedirects(desc_res, detail_url)
        self.assertContains(desc_res, "Cập nhật sách thành công")
        self.book_active.refresh_from_db()
        self.assertEqual(self.book_active.mo_ta, "Mô tả cập nhật từ form cũ.")
        self.assertEqual(self.book_active.isbn, "9780140449136")

        # In-flight race: book becomes discontinued after initial view load and before lock.
        def discontinue_then_update(target_book, **kwargs):
            Sach.objects.filter(pk=target_book.pk).update(
                trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH
            )
            return update_book(target_book, **kwargs)

        Sach.objects.filter(pk=self.book_active.pk).update(
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
            mo_ta="Trước race.",
        )
        with patch("apps.books.views.update_book", side_effect=discontinue_then_update):
            race_reject = self.client.post(
                edit_url,
                base_stale_payload(
                    ten_sach="Đổi tên giữa request",
                    mo_ta="Mô tả không được lưu.",
                ),
            )
        self.assertEqual(race_reject.status_code, 200)
        self.assertContains(race_reject, BOOK_DISCONTINUED_EDIT_MESSAGE)
        self.assertTrue(race_reject.context["form"].is_discontinued_edit)
        self.book_active.refresh_from_db()
        self.assertEqual(self.book_active.ten_sach, "Mắt biếc")
        self.assertEqual(self.book_active.mo_ta, "Trước race.")

        Sach.objects.filter(pk=self.book_active.pk).update(
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
        )
        with patch("apps.books.views.update_book", side_effect=discontinue_then_update):
            race_desc_ok = self.client.post(
                edit_url,
                base_stale_payload(mo_ta="Chỉ đổi mô tả giữa request."),
                follow=True,
            )
        self.assertRedirects(race_desc_ok, detail_url)
        self.assertContains(race_desc_ok, "Cập nhật sách thành công")
        self.book_active.refresh_from_db()
        self.assertEqual(self.book_active.mo_ta, "Chỉ đổi mô tả giữa request.")
        self.assertEqual(self.book_active.ten_sach, "Mắt biếc")

    def test_discontinue_book_validation_success_audit_and_already_stopped(self):
        self.client.force_login(self.inv_user)
        url = reverse("books:discontinue", kwargs={"ma_sach": self.book_active.pk})
        detail_url = (
            reverse("books:detail", kwargs={"ma_sach": self.book_active.pk})
            + "?source=manage"
        )

        get_res = self.client.get(url)
        self.assertEqual(get_res.status_code, 200)
        self.assertTemplateUsed(get_res, "books/book_discontinue.html")
        disc_token = get_res.context["form"]["book_token"].value()

        for bad_reason in ("", "    ", "x" * 256):
            with self.subTest(bad_reason=len(bad_reason)):
                bad_res = self.client.post(
                    url, {"book_token": disc_token, "ly_do": bad_reason}
                )
                self.assertEqual(bad_res.status_code, 200)
                self.assertIn("ly_do", bad_res.context["form"].errors)

        self.book_active.refresh_from_db()
        self.assertEqual(
            self.book_active.trang_thai_kinh_doanh,
            TrangThaiKinhDoanh.DANG_KINH_DOANH,
        )
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

        ok_res = self.client.post(
            url, {"book_token": disc_token, "ly_do": "  Ngừng tái bản  "}, follow=True
        )
        self.assertRedirects(ok_res, detail_url)
        self.book_active.refresh_from_db()
        self.assertEqual(
            self.book_active.trang_thai_kinh_doanh,
            TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
        )
        self.assertEqual(self.book_active.ten_sach, "Mắt biếc")
        self.assertEqual(self.book_active.gia_ban_hien_hanh, 110000)
        self.assertEqual(list(self.book_active.tac_gia.all()), [self.tg_active])
        self.assertEqual(list(self.book_active.the_loai.all()), [self.tl_active])

        log = NhatKyThaoTac.objects.get()
        self.assertEqual(log.loai_doi_tuong, "Sach")
        self.assertEqual(log.ma_doi_tuong, self.book_active.pk)
        self.assertEqual(log.hanh_dong, "NGUNG_KINH_DOANH")
        self.assertEqual(log.ly_do, "Ngừng tái bản")
        self.assertEqual(log.tai_khoan_id, self.inv_user.pk)
        self.assertEqual(
            json.loads(log.du_lieu_truoc),
            {"trang_thai_kinh_doanh": "DANG_KINH_DOANH"},
        )
        self.assertEqual(
            json.loads(log.du_lieu_sau),
            {"trang_thai_kinh_doanh": "NGUNG_KINH_DOANH"},
        )

        # AF-05: already discontinued on GET and POST -> message, no new audit row.
        for method in ("get", "post"):
            with self.subTest(repeat_method=method):
                repeat_res = getattr(self.client, method)(
                    url, {"book_token": disc_token, "ly_do": "Lần hai"}, follow=True
                )
                self.assertRedirects(repeat_res, detail_url)
                self.assertContains(repeat_res, "Sách đã ngừng kinh doanh")
        self.assertEqual(NhatKyThaoTac.objects.count(), 1)

    def test_delete_book_allowed_for_admin_and_superuser_with_audit_snapshot(self):
        self.client.force_login(self.admin_user)
        delete_url = reverse("books:delete", kwargs={"ma_sach": self.book_active.pk})
        get_res = self.client.get(delete_url)
        self.assertEqual(get_res.status_code, 200)
        token = get_res.context["confirm_token"]
        self.assertContains(
            get_res, f'<input type="hidden" name="confirm_token" value="{token}">'
        )

        res = self.client.post(delete_url, {"confirm_token": token}, follow=True)
        self.assertRedirects(res, reverse("books:manage_list"))
        self.assertContains(res, "Xóa sách thành công")
        self.assertFalse(Sach.objects.filter(pk=self.book_active.pk).exists())
        self.assertFalse(TonKho.objects.filter(sach_id=self.book_active.pk).exists())
        self.assertFalse(SachTacGia.objects.filter(sach_id=self.book_active.pk).exists())
        self.assertFalse(SachTheLoai.objects.filter(sach_id=self.book_active.pk).exists())

        log = NhatKyThaoTac.objects.get(ma_doi_tuong=self.book_active.pk)
        self.assertEqual(log.loai_doi_tuong, "Sach")
        self.assertEqual(log.hanh_dong, "XOA")
        self.assertIsNone(log.du_lieu_sau)
        self.assertEqual(log.tai_khoan_id, self.admin_user.pk)
        snapshot = json.loads(log.du_lieu_truoc)
        self.assertEqual(snapshot["ma_sach"], self.book_active.pk)
        self.assertEqual(snapshot["ten_sach"], "Mắt biếc")
        self.assertEqual(snapshot["tac_gia"], [self.tg_active.pk])
        self.assertEqual(snapshot["the_loai"], [self.tl_active.pk])

        # Superuser without explicit group also has Admin delete access.
        self.client.force_login(self.super_user)
        slash_delete = reverse("books:delete", kwargs={"ma_sach": self.book_stopped.pk})
        slash_token = compute_book_delete_token(self.book_stopped)
        super_res = self.client.post(slash_delete, {"confirm_token": slash_token})
        self.assertRedirects(
            super_res, reverse("books:manage_list"), fetch_redirect_response=False
        )
        self.assertFalse(Sach.objects.filter(pk=self.book_stopped.pk).exists())

    def test_stale_delete_confirmation_cannot_delete_reused_book_code(self):
        self.client.force_login(self.admin_user)
        book_a = create_book(
            ten_sach="Sách A sắp xóa",
            isbn="978-0-306-40615-7",
            nam_xuat_ban=2023,
            gia_ban_hien_hanh=90000,
            mo_ta="",
            nha_xuat_ban=self.nxb_active,
            authors=[self.tg_active],
            categories=[self.tl_active],
        )
        delete_url = reverse("books:delete", kwargs={"ma_sach": book_a.ma_sach})
        stale_token = self.client.get(delete_url).context["confirm_token"]

        # First admin deletes book A.
        first_res = self.client.post(delete_url, {"confirm_token": stale_token})
        self.assertEqual(first_res.status_code, 302)

        # A new book B is created and reuses book A's ma_sach.
        book_b = create_book(
            ten_sach="Sách B mã tái sử dụng",
            isbn="0-306-40615-2",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=150000,
            mo_ta="",
            nha_xuat_ban=self.nxb_active_2,
            authors=[self.tg_active_2],
            categories=[self.tl_active_2],
        )
        self.assertEqual(book_b.ma_sach, book_a.ma_sach)

        # Second admin submits the stale confirmation form (or omits the token).
        for payload in ({"confirm_token": stale_token}, {}):
            with self.subTest(payload=payload):
                stale_res = self.client.post(delete_url, payload)
                self.assertEqual(stale_res.status_code, 200)
                self.assertContains(stale_res, "Thông tin sách đã thay đổi")
                self.assertTrue(Sach.objects.filter(pk=book_b.pk, isbn=book_b.isbn).exists())

        delete_logs = list(NhatKyThaoTac.objects.filter(hanh_dong="XOA"))
        self.assertEqual(len(delete_logs), 1)
        self.assertEqual(json.loads(delete_logs[0].du_lieu_truoc)["isbn"], book_a.isbn)

    def test_delete_book_blocked_by_related_records_and_db_constraints(self):
        self.client.force_login(self.admin_user)
        delete_url = reverse("books:delete", kwargs={"ma_sach": self.book_active.pk})
        token = compute_book_delete_token(self.book_active)

        with patch("apps.books.views.get_delete_blockers", return_value=["tồn kho"]):
            get_res = self.client.get(delete_url)
            self.assertEqual(get_res.status_code, 200)
            self.assertContains(get_res, "Không thể xóa sách")

        with patch("apps.books.services.get_delete_blockers", return_value=["tồn kho"]):
            post_res = self.client.post(delete_url, {"confirm_token": token})
            self.assertEqual(post_res.status_code, 200)
            self.assertContains(post_res, "Không thể xóa sách")

        for exc in (
            ProtectedError("protected", set()),
            IntegrityError("fk violation"),
        ):
            with self.subTest(exc=type(exc).__name__):
                with patch.object(Sach, "delete", side_effect=exc):
                    res = self.client.post(delete_url, {"confirm_token": token})
                    self.assertEqual(res.status_code, 200)
                    self.assertContains(res, "Không thể xóa sách")

        self.assertTrue(Sach.objects.filter(pk=self.book_active.pk).exists())
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_unknown_book_returns_cn06_404_on_management_routes(self):
        self.client.force_login(self.admin_user)
        for code in ("KHONG-TON-TAI", "VH/2024/99"):
            for url_name in ("books:update", "books:discontinue", "books:delete"):
                url = reverse(url_name, kwargs={"ma_sach": code})
                for method in ("get", "post"):
                    with self.subTest(code=code, url_name=url_name, method=method):
                        res = getattr(self.client, method)(url)
                        self.assertEqual(res.status_code, 404)
                        self.assertTemplateUsed(res, "books/book_not_found.html")
                        self.assertContains(res, "Không tìm thấy sách", status_code=404)

    def test_database_error_shows_message_and_rolls_back_all_mutations(self):
        self.client.force_login(self.admin_user)
        before_count = Sach.objects.count()
        m2m_manager_cls = type(self.book_active.tac_gia)

        with patch.object(m2m_manager_cls, "set", side_effect=DatabaseError("fail")):
            create_res = self.client.post(reverse("books:create"), self._valid_payload())
        self.assertEqual(create_res.status_code, 200)
        self.assertContains(create_res, "Thao tác không thành công. Vui lòng thử lại.")
        self.assertNotContains(create_res, "Thêm sách thành công")
        self.assertEqual(Sach.objects.count(), before_count)

        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        active_token = compute_book_identity_token(self.book_active.pk)
        with patch.object(m2m_manager_cls, "set", side_effect=DatabaseError("fail")):
            edit_res = self.client.post(
                edit_url,
                self._valid_payload(
                    book_token=active_token,
                    ten_sach="Tên không được lưu",
                    isbn=self.book_active.isbn,
                    gia_ban_hien_hanh="500000",
                ),
            )
        self.assertEqual(edit_res.status_code, 200)
        self.assertContains(edit_res, "Thao tác không thành công. Vui lòng thử lại.")
        self.assertNotContains(edit_res, "Cập nhật sách thành công")
        self.book_active.refresh_from_db()
        self.assertEqual(self.book_active.ten_sach, "Mắt biếc")
        self.assertEqual(self.book_active.gia_ban_hien_hanh, 110000)

        disc_url = reverse("books:discontinue", kwargs={"ma_sach": self.book_active.pk})
        with patch(
            "apps.books.services.record_audit_log",
            side_effect=DatabaseError("audit fail"),
        ):
            disc_res = self.client.post(
                disc_url, {"book_token": active_token, "ly_do": "Lỗi ghi log"}
            )
        self.assertEqual(disc_res.status_code, 200)
        self.assertContains(disc_res, "Thao tác không thành công. Vui lòng thử lại.")
        self.book_active.refresh_from_db()
        self.assertEqual(
            self.book_active.trang_thai_kinh_doanh,
            TrangThaiKinhDoanh.DANG_KINH_DOANH,
        )
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

        del_url = reverse("books:delete", kwargs={"ma_sach": self.book_active.pk})
        del_token = compute_book_delete_token(self.book_active)
        with patch(
            "apps.books.services.record_audit_log",
            side_effect=DatabaseError("audit fail"),
        ):
            del_res = self.client.post(del_url, {"confirm_token": del_token})
        self.assertEqual(del_res.status_code, 200)
        self.assertContains(del_res, "Thao tác không thành công. Vui lòng thử lại.")
        self.assertNotContains(del_res, "Xóa sách thành công")
        self.assertTrue(Sach.objects.filter(pk=self.book_active.pk).exists())
        self.assertTrue(TonKho.objects.filter(sach_id=self.book_active.pk).exists())
        self.assertEqual(SachTacGia.objects.filter(sach_id=self.book_active.pk).count(), 1)
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_detail_page_displays_allowed_management_actions(self):
        search_active_url = reverse(
            "books:detail", kwargs={"ma_sach": self.book_active.pk}
        )
        search_stopped_url = reverse(
            "books:detail", kwargs={"ma_sach": self.book_stopped.pk}
        )
        active_url = f"{search_active_url}?source=manage"
        stopped_url = f"{search_stopped_url}?source=manage"

        edit_active = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        disc_active = reverse(
            "books:discontinue", kwargs={"ma_sach": self.book_active.pk}
        )
        del_active = reverse("books:delete", kwargs={"ma_sach": self.book_active.pk})
        edit_stopped = reverse("books:update", kwargs={"ma_sach": self.book_stopped.pk})
        disc_stopped = reverse(
            "books:discontinue", kwargs={"ma_sach": self.book_stopped.pk}
        )
        del_stopped = reverse("books:delete", kwargs={"ma_sach": self.book_stopped.pk})

        self.client.force_login(self.sales_user)
        sales_res = self.client.get(f"{search_active_url}?source=manage&q=mat")
        self.assertNotContains(sales_res, edit_active)
        self.assertNotContains(sales_res, disc_active)
        self.assertNotContains(sales_res, del_active)
        self.assertEqual(sales_res.context["back_url"], "/books/?q=mat")

        self.client.force_login(self.inv_user)
        inv_active = self.client.get(f"{search_active_url}?source=manage&q=mat")
        self.assertContains(inv_active, edit_active)
        self.assertContains(inv_active, disc_active)
        self.assertNotContains(inv_active, del_active)
        self.assertEqual(inv_active.context["back_url"], "/books/manage/?q=mat")

        inv_stopped = self.client.get(stopped_url)
        self.assertContains(inv_stopped, edit_stopped)
        self.assertNotContains(inv_stopped, disc_stopped)
        self.assertNotContains(inv_stopped, del_stopped)

        for admin_like in (self.admin_user, self.super_user):
            self.client.force_login(admin_like)
            res_active = self.client.get(active_url)
            self.assertContains(res_active, edit_active)
            self.assertContains(res_active, disc_active)
            self.assertContains(res_active, del_active)

            res_stopped = self.client.get(stopped_url)
            self.assertContains(res_stopped, edit_stopped)
            self.assertNotContains(res_stopped, disc_stopped)
            self.assertContains(res_stopped, del_stopped)

        # Opened from book search (no source=manage): read-only for every role.
        for user in (self.inv_user, self.admin_user, self.super_user):
            self.client.force_login(user)
            for url, codes in (
                (search_active_url, (edit_active, disc_active, del_active)),
                (search_stopped_url, (edit_stopped, disc_stopped, del_stopped)),
            ):
                res = self.client.get(f"{url}?q=mat")
                self.assertEqual(res.status_code, 200)
                for code in codes:
                    self.assertNotContains(res, code)
                self.assertEqual(res.context["back_url"], "/books/?q=mat")

    def test_catalog_database_error_during_create_and_update_get_or_post_returns_200(self):
        self.client.force_login(self.admin_user)
        create_url = reverse("books:create")
        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        initial_count = Sach.objects.count()
        create_payload = self._valid_payload()
        edit_payload = self._valid_payload(
            book_token=compute_book_identity_token(self.book_active.pk),
            ten_sach="Không được lưu",
            isbn=self.book_active.isbn,
        )

        with patch.object(TacGia.objects, "order_by", side_effect=DatabaseError("down")):
            for url, method, payload, expected_msg in (
                (create_url, "get", None, "Không thể tải dữ liệu sách. Vui lòng thử lại."),
                (create_url, "post", create_payload, "Thao tác không thành công. Vui lòng thử lại."),
                (edit_url, "get", None, "Không thể tải dữ liệu sách. Vui lòng thử lại."),
                (edit_url, "post", edit_payload, "Thao tác không thành công. Vui lòng thử lại."),
            ):
                with self.subTest(phase="load", url=url, method=method):
                    res = (
                        self.client.get(url)
                        if method == "get"
                        else self.client.post(url, payload)
                    )
                    self.assertEqual(res.status_code, 200)
                    self.assertContains(res, expected_msg)

        with (
            patch.object(BookForm, "is_valid", side_effect=DatabaseError("validate fail")),
            patch.object(CatalogChoiceIterator, "__iter__", side_effect=DatabaseError("render fail")),
        ):
            for url, payload in ((create_url, create_payload), (edit_url, edit_payload)):
                with self.subTest(phase="validate_and_render", url=url):
                    res = self.client.post(url, payload)
                    self.assertEqual(res.status_code, 200)
                    self.assertContains(
                        res, "Thao tác không thành công. Vui lòng thử lại.", count=1
                    )

        self.assertEqual(Sach.objects.count(), initial_count)
        self.book_active.refresh_from_db()
        self.assertEqual(self.book_active.ten_sach, "Mắt biếc")

    def test_management_list_pagination_preserves_filters_and_handles_bad_pages(self):
        page_size = book_views.MANAGE_LIST_PAGE_SIZE
        extra_total = page_size + 5
        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"PG-{idx:03d}",
                    isbn=f"9786045000{idx:03d}",
                    ten_sach=f"Sách phân trang {idx:03d}",
                    nam_xuat_ban=2024,
                    gia_ban_hien_hanh=100000,
                    nha_xuat_ban=self.nxb_active,
                )
                for idx in range(extra_total)
            ]
        )
        self.client.force_login(self.admin_user)
        manage_url = reverse("books:manage_list")

        page1 = self.client.get(manage_url)
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(len(page1.context["book_rows"]), page_size)
        self.assertEqual(page1.context["result_count"], extra_total + 2)
        self.assertContains(page1, "?page=2")

        page2 = self.client.get(manage_url, {"page": "2"})
        self.assertEqual(page2.status_code, 200)
        self.assertEqual(len(page2.context["book_rows"]), 7)
        codes_p1 = {row["ma_sach"] for row in page1.context["book_rows"]}
        codes_p2 = {row["ma_sach"] for row in page2.context["book_rows"]}
        self.assertTrue(codes_p1.isdisjoint(codes_p2))
        self.assertEqual(len(codes_p1 | codes_p2), extra_total + 2)

        filtered_p1 = self.client.get(
            manage_url, {"q": "phan trang", "gia_tu": "90000", "ket_hop": "AND"}
        )
        self.assertEqual(filtered_p1.status_code, 200)
        self.assertEqual(len(filtered_p1.context["book_rows"]), page_size)
        self.assertEqual(filtered_p1.context["result_count"], extra_total)
        next_url = filtered_p1.context["next_page_url"]
        self.assertIn("q=phan+trang", next_url)
        self.assertIn("gia_tu=90000", next_url)
        self.assertIn("ket_hop=AND", next_url)
        self.assertIn("page=2", next_url)

        filtered_p2 = self.client.get(next_url)
        self.assertEqual(filtered_p2.status_code, 200)
        self.assertEqual(len(filtered_p2.context["book_rows"]), 5)

        for raw_page, expected_page in (
            ("abc", 1),
            ("0", 1),
            ("-3", 1),
            ("999", 2),
            ("9" * 5000, 1),
        ):
            with self.subTest(raw_page=raw_page[:10]):
                res = self.client.get(manage_url, {"page": raw_page})
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.context["page_obj"].number, expected_page)

    def test_oversized_integer_price_and_year_return_field_errors(self):
        self.client.force_login(self.admin_user)
        initial_count = Sach.objects.count()
        cases = (
            ("gia_ban_hien_hanh", "9" * 5000),
            ("gia_ban_hien_hanh", "-" + "9" * 5000),
            ("gia_ban_hien_hanh", "0" * 5000),
            ("gia_ban_hien_hanh", str(MAX_BOOK_PRICE + 1)),
            ("nam_xuat_ban", "9" * 5000),
            ("nam_xuat_ban", "-" + "9" * 5000),
            ("nam_xuat_ban", "0" * 5000),
        )
        for field, value in cases:
            with self.subTest(field=field, length=len(value), prefix=value[:2]):
                res = self.client.post(
                    reverse("books:create"), self._valid_payload(**{field: value})
                )
                self.assertEqual(res.status_code, 200)
                self.assertIn(field, res.context["form"].errors)
        self.assertEqual(Sach.objects.count(), initial_count)

    @staticmethod
    def _parse_picker_selects(html_text, field_name):
        """Return active row selects and template option values for a catalog picker."""

        class PickerParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.in_template = False
                self.current_select = None
                self.current_option = None
                self.rows = []
                self.template_options = []
                self.remove_buttons = []
                self.picker_depth = 0
                self.in_target_picker = False

            def handle_starttag(self, tag, attrs):
                attr_map = dict(attrs)
                if tag == "div" and "data-catalog-picker" in attr_map:
                    if attr_map.get("data-field-name") == field_name:
                        self.in_target_picker = True
                        self.picker_depth = 1
                        return
                if self.in_target_picker:
                    if tag == "div":
                        self.picker_depth += 1
                    elif tag == "template":
                        self.in_template = True
                    elif tag == "button" and "data-picker-remove" in attr_map and not self.in_template:
                        self.remove_buttons.append(attr_map)
                    elif tag == "select" and attr_map.get("name") == field_name:
                        self.current_select = {
                            "selected": "",
                            "disabled": "disabled" in attr_map,
                            "options": [],
                        }
                    elif tag == "option" and self.current_select is not None:
                        self.current_option = {
                            "value": attr_map.get("value", ""),
                            "selected": "selected" in attr_map,
                            "inactive": attr_map.get("data-inactive") == "true",
                            "label": "",
                        }

            def handle_data(self, data):
                if self.current_option is not None:
                    self.current_option["label"] += data

            def handle_endtag(self, tag):
                if not self.in_target_picker:
                    return
                if tag == "option" and self.current_option is not None:
                    self.current_option["label"] = self.current_option["label"].strip()
                    if self.current_option["selected"]:
                        self.current_select["selected"] = self.current_option["value"]
                    self.current_select["options"].append(self.current_option)
                    self.current_option = None
                elif tag == "select" and self.current_select is not None:
                    if self.in_template:
                        self.template_options = self.current_select["options"]
                    else:
                        self.rows.append(self.current_select)
                    self.current_select = None
                elif tag == "template":
                    self.in_template = False
                elif tag == "div":
                    self.picker_depth -= 1
                    if self.picker_depth == 0:
                        self.in_target_picker = False

        parser = PickerParser()
        parser.feed(html_text)
        return parser.rows, parser.template_options, parser.remove_buttons

    def test_repeatable_picker_markup_on_add_edit_and_validation_error(self):
        self.client.force_login(self.admin_user)
        add_res = self.client.get(reverse("books:create"))
        self.assertEqual(add_res.status_code, 200)
        add_html = add_res.content.decode("utf-8")
        self.assertIn("catalog_picker.js", add_html)
        self.assertContains(add_res, "Thêm tác giả")
        self.assertContains(add_res, "Thêm thể loại")
        self.assertNotIn('data-field-name="nha_xuat_ban"', add_html)

        for field_name in ("tac_gia", "the_loai"):
            rows, _tmpl, remove_btns = self._parse_picker_selects(add_html, field_name)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["selected"], "")
            self.assertEqual(len(remove_btns), 1)
            self.assertIn("disabled", remove_btns[0])

        self.book_active.tac_gia.set([self.tg_active, self.tg_active_2])
        self.book_active.the_loai.set([self.tl_active, self.tl_inactive_linked])
        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        edit_html = self.client.get(edit_url).content.decode("utf-8")

        author_rows, author_tmpl, author_removes = self._parse_picker_selects(
            edit_html, "tac_gia"
        )
        # Stable ordering by (ten_tac_gia, ma_tac_gia): Nam Cao (TG-B), Nguyễn Nhật Ánh (TG-A).
        self.assertEqual(
            [row["selected"] for row in author_rows],
            [self.tg_active_2.pk, self.tg_active.pk],
        )
        self.assertTrue(all(not row["disabled"] for row in author_rows))
        self.assertEqual(len(author_removes), 2)
        self.assertTrue(all("disabled" not in btn for btn in author_removes))
        self.assertNotIn(
            self.tg_inactive_linked.pk, [opt["value"] for opt in author_tmpl]
        )

        cat_rows, cat_tmpl, cat_removes = self._parse_picker_selects(
            edit_html, "the_loai"
        )
        self.assertEqual(
            [row["selected"] for row in cat_rows],
            [self.tl_inactive_linked.pk, self.tl_active.pk],
        )
        self.assertTrue(all(not row["disabled"] for row in cat_rows))
        self.assertEqual(len(cat_removes), 2)
        inactive_opts_row0 = [
            opt for opt in cat_rows[0]["options"] if opt["value"] == self.tl_inactive_linked.pk
        ]
        self.assertEqual(len(inactive_opts_row0), 1)
        self.assertTrue(inactive_opts_row0[0]["inactive"])
        self.assertIn("(Ngừng sử dụng)", inactive_opts_row0[0]["label"])
        self.assertNotIn(
            self.tl_inactive_linked.pk, [opt["value"] for opt in cat_rows[1]["options"]]
        )
        self.assertNotIn(
            self.tl_inactive_linked.pk, [opt["value"] for opt in cat_tmpl]
        )

        # Discontinued book renders disabled selects with no add/remove buttons or template.
        self.book_stopped.tac_gia.set([self.tg_active, self.tg_active_2])
        self.book_stopped.the_loai.set([self.tl_active, self.tl_inactive_linked])
        stopped_html = self.client.get(
            reverse("books:update", kwargs={"ma_sach": self.book_stopped.pk})
        ).content.decode("utf-8")
        stopped_authors, stopped_author_tmpl, stopped_author_removes = (
            self._parse_picker_selects(stopped_html, "tac_gia")
        )
        self.assertEqual(
            [row["selected"] for row in stopped_authors],
            [self.tg_active_2.pk, self.tg_active.pk],
        )
        self.assertTrue(all(row["disabled"] for row in stopped_authors))
        self.assertEqual(stopped_author_tmpl, [])
        self.assertEqual(stopped_author_removes, [])

        stopped_cats, stopped_cat_tmpl, stopped_cat_removes = (
            self._parse_picker_selects(stopped_html, "the_loai")
        )
        self.assertEqual(
            [row["selected"] for row in stopped_cats],
            [self.tl_inactive_linked.pk, self.tl_active.pk],
        )
        self.assertTrue(all(row["disabled"] for row in stopped_cats))
        self.assertEqual(stopped_cat_tmpl, [])
        self.assertEqual(stopped_cat_removes, [])
        self.assertNotIn("data-picker-add", stopped_html)
        self.assertNotIn("data-picker-template", stopped_html)

        invalid_res = self.client.post(
            reverse("books:create"),
            self._valid_payload(
                ten_sach="",
                tac_gia=[self.tg_active.pk, "", self.tg_active_2.pk],
                the_loai=[self.tl_active_2.pk, self.tl_active.pk],
            ),
        )
        self.assertEqual(invalid_res.status_code, 200)
        invalid_html = invalid_res.content.decode("utf-8")
        re_authors, _, _ = self._parse_picker_selects(invalid_html, "tac_gia")
        re_cats, _, _ = self._parse_picker_selects(invalid_html, "the_loai")
        self.assertEqual(
            [row["selected"] for row in re_authors],
            [self.tg_active.pk, self.tg_active_2.pk],
        )
        self.assertEqual(
            [row["selected"] for row in re_cats],
            [self.tl_active_2.pk, self.tl_active.pk],
        )

    def test_repeatable_picker_repeated_values_and_empty_row_handling(self):
        self.client.force_login(self.admin_user)
        initial_count = Sach.objects.count()

        for field_name, empty_values, expected_msg in (
            ("tac_gia", ["", "   "], "Vui lòng chọn ít nhất một tác giả."),
            ("the_loai", ["", ""], "Vui lòng chọn ít nhất một thể loại."),
        ):
            with self.subTest(empty_field=field_name):
                res = self.client.post(
                    reverse("books:create"),
                    self._valid_payload(**{field_name: empty_values}),
                )
                self.assertEqual(res.status_code, 200)
                self.assertIn(expected_msg, res.context["form"].errors[field_name])
        self.assertEqual(Sach.objects.count(), initial_count)

        create_res = self.client.post(
            reverse("books:create"),
            self._valid_payload(
                isbn="978-0-306-40615-7",
                tac_gia=["", self.tg_active.pk, "   ", self.tg_active_2.pk, ""],
                the_loai=[self.tl_active.pk, "", self.tl_active_2.pk],
            ),
        )
        self.assertEqual(create_res.status_code, 302)
        created = Sach.objects.get(isbn="9780306406157")
        self.assertEqual(
            set(created.tac_gia.values_list("pk", flat=True)),
            {self.tg_active.pk, self.tg_active_2.pk},
        )
        self.assertEqual(
            set(created.the_loai.values_list("pk", flat=True)),
            {self.tl_active.pk, self.tl_active_2.pk},
        )

        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        edit_res = self.client.post(
            edit_url,
            self._valid_payload(
                book_token=compute_book_identity_token(self.book_active.pk),
                isbn=self.book_active.isbn,
                tac_gia=[self.tg_active_2.pk, "", self.tg_active.pk],
                the_loai=["", self.tl_active_2.pk, self.tl_active.pk, ""],
            ),
        )
        self.assertEqual(edit_res.status_code, 302)
        self.assertEqual(
            set(self.book_active.tac_gia.values_list("pk", flat=True)),
            {self.tg_active.pk, self.tg_active_2.pk},
        )
        self.assertEqual(
            set(self.book_active.the_loai.values_list("pk", flat=True)),
            {self.tl_active.pk, self.tl_active_2.pk},
        )

    def test_repeatable_picker_rejects_duplicate_selections_without_saving(self):
        self.client.force_login(self.admin_user)
        initial_count = Sach.objects.count()

        dup_cases = (
            (
                "tac_gia",
                [self.tg_active.pk, self.tg_active.pk],
                f"Tác giả bị trùng: {self.tg_active.ten_tac_gia}.",
            ),
            (
                "the_loai",
                [self.tl_active.pk, "", self.tl_active.pk],
                f"Thể loại bị trùng: {self.tl_active.ten_the_loai}.",
            ),
        )
        for field_name, values, expected_prefix in dup_cases:
            with self.subTest(mode="create", field=field_name):
                res = self.client.post(
                    reverse("books:create"),
                    self._valid_payload(**{field_name: values}),
                )
                self.assertEqual(res.status_code, 200)
                error_text = " ".join(res.context["form"].errors[field_name])
                self.assertIn(expected_prefix, error_text)
                rows, _, _ = self._parse_picker_selects(
                    res.content.decode("utf-8"), field_name
                )
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[0]["selected"], values[0])
                self.assertEqual(rows[1]["selected"], values[-1])
        self.assertEqual(Sach.objects.count(), initial_count)

        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        active_token = compute_book_identity_token(self.book_active.pk)
        for field_name, values, expected_prefix in (
            (
                "tac_gia",
                [self.tg_active_2.pk, self.tg_active_2.pk],
                f"Tác giả bị trùng: {self.tg_active_2.ten_tac_gia}.",
            ),
            (
                "the_loai",
                [self.tl_active_2.pk, self.tl_active_2.pk],
                f"Thể loại bị trùng: {self.tl_active_2.ten_the_loai}.",
            ),
        ):
            with self.subTest(mode="update", field=field_name):
                res = self.client.post(
                    edit_url,
                    self._valid_payload(
                        book_token=active_token,
                        isbn=self.book_active.isbn,
                        **{field_name: values},
                    ),
                )
                self.assertEqual(res.status_code, 200)
                error_text = " ".join(res.context["form"].errors[field_name])
                self.assertIn(expected_prefix, error_text)
        self.assertEqual(
            list(self.book_active.tac_gia.values_list("pk", flat=True)),
            [self.tg_active.pk],
        )
        self.assertEqual(
            list(self.book_active.the_loai.values_list("pk", flat=True)),
            [self.tl_active.pk],
        )

    def test_malformed_and_non_ascii_tokens_return_stale_message_without_500(self):
        self.client.force_login(self.admin_user)
        delete_url = reverse("books:delete", kwargs={"ma_sach": self.book_active.pk})
        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        disc_url = reverse("books:discontinue", kwargs={"ma_sach": self.book_active.pk})

        for bad_token in ("é", "tiếng Việt", "x" * 512, ""):
            with self.subTest(action="delete", token_len=len(bad_token)):
                res = self.client.post(delete_url, {"confirm_token": bad_token})
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "Thông tin sách đã thay đổi")
            with self.subTest(action="update", token_len=len(bad_token)):
                res = self.client.post(
                    edit_url,
                    self._valid_payload(
                        book_token=bad_token,
                        ten_sach="Không đổi",
                        isbn=self.book_active.isbn,
                    ),
                )
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "Sách đã bị xóa hoặc được thay thế")
            with self.subTest(action="discontinue", token_len=len(bad_token)):
                res = self.client.post(
                    disc_url, {"book_token": bad_token, "ly_do": "Không hợp lệ"}
                )
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "Sách đã bị xóa hoặc được thay thế")

        self.book_active.refresh_from_db()
        self.assertEqual(self.book_active.ten_sach, "Mắt biếc")
        self.assertEqual(
            self.book_active.trang_thai_kinh_doanh,
            TrangThaiKinhDoanh.DANG_KINH_DOANH,
        )
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_stale_edit_and_discontinue_rejected_after_code_reuse_for_audited_and_orm_delete(
        self,
    ):
        self.client.force_login(self.admin_user)

        for via_view in (True, False):
            with self.subTest(via_view=via_view):
                book_a = create_book(
                    ten_sach="Sách A gốc",
                    isbn="978-0-306-40615-7",
                    nam_xuat_ban=2023,
                    gia_ban_hien_hanh=90000,
                    mo_ta="",
                    nha_xuat_ban=self.nxb_active,
                    authors=[self.tg_active],
                    categories=[self.tl_active],
                )
                code_a = book_a.ma_sach
                edit_url = reverse("books:update", kwargs={"ma_sach": code_a})
                disc_url = reverse("books:discontinue", kwargs={"ma_sach": code_a})
                stale_edit_token = self.client.get(edit_url).context["form"][
                    "book_token"
                ].value()
                stale_disc_token = self.client.get(disc_url).context["form"][
                    "book_token"
                ].value()

                if via_view:
                    del_url = reverse("books:delete", kwargs={"ma_sach": code_a})
                    del_token = self.client.get(del_url).context["confirm_token"]
                    self.assertEqual(
                        self.client.post(del_url, {"confirm_token": del_token}).status_code,
                        302,
                    )
                else:
                    TonKho.objects.filter(sach=book_a).delete()
                    book_a.delete()

                book_b = create_book(
                    ten_sach="Sách B mới",
                    isbn="0-306-40615-2",
                    nam_xuat_ban=2024,
                    gia_ban_hien_hanh=160000,
                    mo_ta="Giữ nguyên.",
                    nha_xuat_ban=self.nxb_active_2,
                    authors=[self.tg_active_2],
                    categories=[self.tl_active_2],
                )
                self.assertEqual(book_b.ma_sach, code_a)

                stale_edit_res = self.client.post(
                    edit_url,
                    self._valid_payload(
                        book_token=stale_edit_token,
                        ten_sach="Ghi đè nhầm sách B",
                        isbn=book_b.isbn,
                        gia_ban_hien_hanh="50000",
                    ),
                )
                self.assertEqual(stale_edit_res.status_code, 200)
                self.assertContains(stale_edit_res, "Sách đã bị xóa hoặc được thay thế")

                stale_disc_res = self.client.post(
                    disc_url,
                    {"book_token": stale_disc_token, "ly_do": "Ngừng nhầm sách B"},
                )
                self.assertEqual(stale_disc_res.status_code, 200)
                self.assertContains(stale_disc_res, "Sách đã bị xóa hoặc được thay thế")

                book_b.refresh_from_db()
                self.assertEqual(book_b.ten_sach, "Sách B mới")
                self.assertEqual(book_b.gia_ban_hien_hanh, 160000)
                self.assertEqual(
                    book_b.trang_thai_kinh_doanh,
                    TrangThaiKinhDoanh.DANG_KINH_DOANH,
                )
                self.assertEqual(
                    NhatKyThaoTac.objects.filter(hanh_dong="NGUNG_KINH_DOANH").count(),
                    0,
                )
                TonKho.objects.filter(sach=book_b).delete()
                book_b.delete()

    def test_concurrent_field_edit_on_same_book_does_not_block_open_edit_or_discontinue(
        self,
    ):
        self.client.force_login(self.admin_user)
        edit_url = reverse("books:update", kwargs={"ma_sach": self.book_active.pk})
        disc_url = reverse("books:discontinue", kwargs={"ma_sach": self.book_active.pk})

        edit_token = self.client.get(edit_url).context["form"]["book_token"].value()
        disc_token = self.client.get(disc_url).context["form"]["book_token"].value()

        # Another session updates the same book's fields, including ISBN.
        self.book_active.ten_sach = "Tên sửa xen giữa"
        self.book_active.isbn = "9780306406157"
        self.book_active.gia_ban_hien_hanh = 125000
        self.book_active.save()

        edit_res = self.client.post(
            edit_url,
            self._valid_payload(
                book_token=edit_token,
                ten_sach="Tên cập nhật hợp lệ sau đó",
                isbn="0-306-40615-2",
                gia_ban_hien_hanh="140000",
            ),
        )
        self.assertEqual(edit_res.status_code, 302)
        self.book_active.refresh_from_db()
        self.assertEqual(self.book_active.ten_sach, "Tên cập nhật hợp lệ sau đó")
        self.assertEqual(self.book_active.isbn, "9780306406157")
        self.assertEqual(self.book_active.gia_ban_hien_hanh, 140000)

        disc_res = self.client.post(
            disc_url,
            {"book_token": disc_token, "ly_do": "Ngừng kinh doanh hợp lệ"},
        )
        self.assertEqual(disc_res.status_code, 302)
        self.book_active.refresh_from_db()
        self.assertEqual(
            self.book_active.trang_thai_kinh_doanh,
            TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
        )


class BookStockIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        def make_user(username, roles):
            user = User.objects.create_user(username=username, password="Password@123")
            for role_name in roles:
                group, _ = Group.objects.get_or_create(name=role_name)
                user.groups.add(group)
            return user

        cls.admin_user = make_user("stk_admin", (ADMIN,))
        cls.inv_user = make_user("stk_inv", (INVENTORY,))
        cls.sales_user = make_user("stk_sales", (SALES,))

        cls.nxb = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-STK", ten_nha_xuat_ban="NXB Kho Sách"
        )
        cls.author = TacGia.objects.create(
            ma_tac_gia="TG-STK", ten_tac_gia="Tác giả Kho"
        )
        cls.category = TheLoai.objects.create(
            ma_the_loai="TL-STK", ten_the_loai="Thể loại Kho"
        )

    def _create_book(self, code: str, isbn: str, title: str, *, stopped: bool = False) -> Sach:
        status = (
            TrangThaiKinhDoanh.NGUNG_KINH_DOANH
            if stopped
            else TrangThaiKinhDoanh.DANG_KINH_DOANH
        )
        book = Sach.objects.create(
            ma_sach=code,
            isbn=isbn,
            ten_sach=title,
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=95000,
            trang_thai_kinh_doanh=status,
            nha_xuat_ban=self.nxb,
        )
        book.tac_gia.add(self.author)
        book.the_loai.add(self.category)
        return book

    def _extract_stock_dd(self, response) -> str:
        match = re.search(
            r"<dt[^>]*>Số lượng tồn</dt>\s*<dd[^>]*>(.*?)</dd>",
            response.content.decode("utf-8"),
            re.DOTALL,
        )
        self.assertIsNotNone(match, "Missing 'Số lượng tồn' detail item in response.")
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", match.group(1))).strip()

    def _form_field_names(self, response) -> set[str]:
        body = response.content.decode("utf-8").split("<main", 1)[1].split("</main>", 1)[0]
        return set(re.findall(r'<(?:input|select|textarea)\b[^>]*\bname="([^"]+)"', body))

    def test_format_stock_uses_vietnamese_dot_thousands_separators(self):
        self.assertEqual(format_stock(0), "0")
        self.assertEqual(format_stock(7), "7")
        self.assertEqual(format_stock(999), "999")
        self.assertEqual(format_stock(1250), "1.250")
        self.assertEqual(format_stock(1250000), "1.250.000")

    def test_stock_displayed_on_lists_detail_and_forms_incl_sales_and_missing_row(self):
        book_stocked = self._create_book("STK-01", "9780140449136", "Sách còn nhiều")
        cong_ton_kho({book_stocked.pk: 1250})
        book_zero = self._create_book("STK-02", "9780140449266", "Sách hết hàng")
        book_missing = self._create_book("STK-03", "9780306406157", "Sách thiếu tồn kho")
        TonKho.objects.filter(sach=book_missing).delete()
        book_stopped = self._create_book(
            "STK-04", "9780321125217", "Sách ngừng bán", stopped=True
        )
        cong_ton_kho({book_stopped.pk: 3456})

        expected_active = {
            book_stocked.pk: "1.250",
            book_zero.pk: "0",
            book_missing.pk: "0",
        }
        expected_all = {**expected_active, book_stopped.pk: "3.456"}

        for user, expected_map in (
            (self.admin_user, expected_all),
            (self.inv_user, expected_all),
            (self.sales_user, expected_active),
        ):
            with self.subTest(view="search", user=user.username):
                self.client.force_login(user)
                res = self.client.get(reverse("books:search"))
                self.assertEqual(res.status_code, 200)
                rows = {row["ma_sach"]: row["ton_kho_display"] for row in res.context["book_rows"]}
                self.assertEqual(rows, expected_map)
                self.assertContains(
                    res,
                    '<td role="cell" class="book-table__num book-table__stock">1.250</td>',
                    html=True,
                )
                self.assertContains(
                    res,
                    '<td role="cell" class="book-table__num book-table__stock"><span class="badge badge--dot badge--danger">Hết hàng</span></td>',
                    html=True,
                )
                self.assertNotContains(
                    res,
                    '<td role="cell" class="book-table__num book-table__stock">—</td>',
                    html=True,
                )

        for user in (self.admin_user, self.inv_user):
            with self.subTest(view="manage_list", user=user.username):
                self.client.force_login(user)
                res = self.client.get(reverse("books:manage_list"))
                self.assertEqual(res.status_code, 200)
                rows = {row["ma_sach"]: row["ton_kho_display"] for row in res.context["book_rows"]}
                self.assertEqual(rows, expected_all)
                self.assertContains(
                    res,
                    '<td role="cell" class="book-table__num book-table__stock">1.250</td>',
                    html=True,
                )
                self.assertContains(
                    res,
                    '<td role="cell" class="book-table__num book-table__stock">3.456</td>',
                    html=True,
                )
                self.assertContains(
                    res,
                    '<td role="cell" class="book-table__num book-table__stock"><span class="badge badge--dot badge--danger">Hết hàng</span></td>',
                    html=True,
                )
                self.assertNotContains(
                    res,
                    '<td role="cell" class="book-table__num book-table__stock">—</td>',
                    html=True,
                )

        for user, expected_map in (
            (self.admin_user, expected_all),
            (self.inv_user, expected_all),
            (self.sales_user, expected_active),
        ):
            self.client.force_login(user)
            for code, expected_text in expected_map.items():
                with self.subTest(view="detail", user=user.username, code=code):
                    res = self.client.get(reverse("books:detail", kwargs={"ma_sach": code}))
                    self.assertEqual(res.status_code, 200)
                    stock_dd = self._extract_stock_dd(res)
                    self.assertEqual(stock_dd, expected_text)
                    self.assertNotIn("—", stock_dd)

        for user in (self.admin_user, self.inv_user):
            self.client.force_login(user)
            with self.subTest(view="create_form", user=user.username):
                create_res = self.client.get(reverse("books:create"))
                self.assertEqual(create_res.status_code, 200)
                stock_dd = self._extract_stock_dd(create_res)
                self.assertTrue(stock_dd.startswith("0"))
                self.assertNotIn("—", stock_dd)
                names = self._form_field_names(create_res)
                self.assertNotIn("so_luong_ton", names)
                self.assertNotIn("ton_kho", names)

            for code, expected_text in expected_all.items():
                with self.subTest(view="update_form", user=user.username, code=code):
                    edit_res = self.client.get(reverse("books:update", kwargs={"ma_sach": code}))
                    self.assertEqual(edit_res.status_code, 200)
                    stock_dd = self._extract_stock_dd(edit_res)
                    self.assertTrue(stock_dd.startswith(expected_text))
                    self.assertNotIn("—", stock_dd)
                    names = self._form_field_names(edit_res)
                    self.assertNotIn("so_luong_ton", names)
                    self.assertNotIn("ton_kho", names)

        self.client.force_login(self.admin_user)
        for code, expected_text in expected_all.items():
            with self.subTest(view="delete_confirm", code=code):
                del_res = self.client.get(reverse("books:delete", kwargs={"ma_sach": code}))
                self.assertEqual(del_res.status_code, 200)
                self.assertEqual(self._extract_stock_dd(del_res), expected_text)

    def test_list_query_count_bounded_for_page_of_20_books(self):
        for idx in range(1, 25):
            book = self._create_book(
                f"QBK-{idx:03d}",
                compute_isbn13(idx),
                f"Sách truy vấn {idx:03d}",
            )
            if idx % 3 == 0:
                cong_ton_kho({book.pk: idx * 100})
            elif idx % 3 == 1:
                TonKho.objects.filter(sach=book).delete()

        for user, url_name in (
            (self.admin_user, "books:search"),
            (self.sales_user, "books:search"),
            (self.admin_user, "books:manage_list"),
            (self.inv_user, "books:manage_list"),
        ):
            with self.subTest(user=user.username, url_name=url_name):
                self.client.force_login(user)
                with self.assertNumQueries(8 + 3):  # session UPDATE and two savepoint queries
                    res = self.client.get(reverse(url_name))
                self.assertEqual(res.status_code, 200)
                rows = res.context["book_rows"]
                self.assertEqual(len(rows), 20)
                by_code = {row["ma_sach"]: row["ton_kho_display"] for row in rows}
                self.assertEqual(by_code["QBK-024"], "2.400")
                self.assertEqual(by_code["QBK-023"], "0")
                self.assertEqual(by_code["QBK-022"], "0")

    def test_cn06_and_cn07_actions_never_change_stock(self):
        book = self._create_book("STK-IMM", "9780140449136", "Sách bất biến tồn")
        cong_ton_kho({book.pk: 75})
        self.client.force_login(self.admin_user)

        self.client.get(reverse("books:search"), {"q": "bat bien"})
        self.client.get(reverse("books:manage_list"))
        self.client.get(reverse("books:detail", kwargs={"ma_sach": book.pk}))
        self.assertEqual(lay_so_luong_ton(book.pk), 75)

        edit_url = reverse("books:update", kwargs={"ma_sach": book.pk})
        edit_token = self.client.get(edit_url).context["form"]["book_token"].value()
        edit_res = self.client.post(
            edit_url,
            {
                "book_token": edit_token,
                "ten_sach": "Sách đã cập nhật",
                "isbn": book.isbn,
                "nam_xuat_ban": "2024",
                "gia_ban_hien_hanh": "120000",
                "tac_gia": [self.author.pk],
                "the_loai": [self.category.pk],
                "nha_xuat_ban": self.nxb.pk,
                "mo_ta": "Mô tả mới",
                "so_luong_ton": "999",
                "ton_kho": "999",
            },
        )
        self.assertEqual(edit_res.status_code, 302)
        self.assertEqual(TonKho.objects.get(sach=book).so_luong_ton, 75)

        disc_url = reverse("books:discontinue", kwargs={"ma_sach": book.pk})
        disc_token = self.client.get(disc_url).context["form"]["book_token"].value()
        disc_res = self.client.post(
            disc_url,
            {"book_token": disc_token, "ly_do": "Ngừng in bản cũ"},
        )
        self.assertEqual(disc_res.status_code, 302)
        book.refresh_from_db()
        self.assertEqual(book.trang_thai_kinh_doanh, TrangThaiKinhDoanh.NGUNG_KINH_DOANH)
        self.assertEqual(TonKho.objects.get(sach=book).so_luong_ton, 75)

        disc_edit_token = self.client.get(edit_url).context["form"]["book_token"].value()
        disc_edit_res = self.client.post(
            edit_url,
            {
                "book_token": disc_edit_token,
                "mo_ta": "Chỉ cập nhật mô tả",
                "so_luong_ton": "0",
                "ton_kho": "0",
            },
        )
        self.assertEqual(disc_edit_res.status_code, 302)
        self.assertEqual(TonKho.objects.get(sach=book).so_luong_ton, 75)

        create_res = self.client.post(
            reverse("books:create"),
            {
                "ten_sach": "Sách tạo mới có gửi tồn giả",
                "isbn": "9780306406157",
                "nam_xuat_ban": "2024",
                "gia_ban_hien_hanh": "85000",
                "tac_gia": [self.author.pk],
                "the_loai": [self.category.pk],
                "nha_xuat_ban": self.nxb.pk,
                "mo_ta": "",
                "so_luong_ton": "500",
                "ton_kho": "500",
            },
        )
        self.assertEqual(create_res.status_code, 302)
        created = Sach.objects.get(isbn="9780306406157")
        self.assertEqual(TonKho.objects.get(sach=created).so_luong_ton, 0)

    def test_delete_zero_stock_and_missing_stock_row_remove_book_and_log_audit(self):
        self.client.force_login(self.admin_user)
        book_zero = self._create_book("DEL-00", "9780140449136", "Sách tồn bằng 0")
        book_missing = self._create_book("DEL-NA", "9780140449266", "Sách không có dòng tồn")
        TonKho.objects.filter(sach=book_missing).delete()

        for book in (book_zero, book_missing):
            with self.subTest(ma_sach=book.pk):
                delete_url = reverse("books:delete", kwargs={"ma_sach": book.pk})
                get_res = self.client.get(delete_url)
                self.assertEqual(get_res.status_code, 200)
                self.assertFalse(get_res.context["is_blocked"])
                token = get_res.context["confirm_token"]

                post_res = self.client.post(delete_url, {"confirm_token": token})
                self.assertRedirects(
                    post_res, reverse("books:manage_list"), fetch_redirect_response=False
                )
                self.assertFalse(Sach.objects.filter(pk=book.pk).exists())
                self.assertFalse(TonKho.objects.filter(sach_id=book.pk).exists())
                self.assertTrue(
                    NhatKyThaoTac.objects.filter(
                        loai_doi_tuong="Sach",
                        ma_doi_tuong=book.pk,
                        hanh_dong="XOA",
                        tai_khoan=self.admin_user,
                    ).exists()
                )

    def test_delete_refused_for_positive_stock_on_get_and_post(self):
        self.client.force_login(self.admin_user)
        book = self._create_book("DEL-POS", "9780140449136", "Sách còn tồn")
        cong_ton_kho({book.pk: 1250})
        expected_msg = "Không thể xóa: sách còn 1.250 cuốn tồn kho."
        self.assertEqual(get_delete_blockers(book), ["Tồn kho"])

        delete_url = reverse("books:delete", kwargs={"ma_sach": book.pk})
        get_res = self.client.get(delete_url)
        self.assertEqual(get_res.status_code, 200)
        self.assertTrue(get_res.context["is_blocked"])
        self.assertContains(get_res, expected_msg)
        self.assertRegex(
            get_res.content.decode("utf-8"),
            r"<button\b[^>]*disabled[^>]*>\s*Xác nhận xóa\s*</button>",
        )

        token = get_res.context["confirm_token"]
        post_res = self.client.post(delete_url, {"confirm_token": token})
        self.assertEqual(post_res.status_code, 200)
        self.assertTrue(post_res.context["is_blocked"])
        self.assertContains(post_res, expected_msg)
        self.assertTrue(Sach.objects.filter(pk=book.pk).exists())
        self.assertEqual(TonKho.objects.get(sach=book).so_luong_ton, 1250)
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_delete_refused_when_stock_increases_in_race_conditions(self):
        self.client.force_login(self.admin_user)

        # Case 1: stock increased between GET confirmation and POST submit.
        book_after_get = self._create_book("RACE-1", "9780140449136", "Sách race sau GET")
        url_1 = reverse("books:delete", kwargs={"ma_sach": book_after_get.pk})
        get_res = self.client.get(url_1)
        self.assertFalse(get_res.context["is_blocked"])
        token_1 = get_res.context["confirm_token"]
        cong_ton_kho({book_after_get.pk: 8})

        post_1 = self.client.post(url_1, {"confirm_token": token_1})
        self.assertEqual(post_1.status_code, 200)
        self.assertContains(post_1, "Không thể xóa: sách còn 8 cuốn tồn kho.")
        self.assertEqual(self._extract_stock_dd(post_1), "8")
        self.assertTrue(Sach.objects.filter(pk=book_after_get.pk).exists())
        self.assertEqual(TonKho.objects.get(sach=book_after_get).so_luong_ton, 8)

        # Case 2: stock increased after view loaded Sach, before delete_book acquires lock.
        book_mid_post = self._create_book("RACE-2", "9780140449266", "Sách race trước lock")
        url_2 = reverse("books:delete", kwargs={"ma_sach": book_mid_post.pk})
        token_2 = compute_book_delete_token(book_mid_post)

        def bump_before_lock(target_book, *, user, expected_token):
            cong_ton_kho({target_book.pk: 12})
            return delete_book(target_book, user=user, expected_token=expected_token)

        with patch("apps.books.views.delete_book", side_effect=bump_before_lock):
            post_2 = self.client.post(url_2, {"confirm_token": token_2})
        self.assertEqual(post_2.status_code, 200)
        self.assertContains(post_2, "Không thể xóa: sách còn 12 cuốn tồn kho.")
        self.assertEqual(self._extract_stock_dd(post_2), "12")
        self.assertTrue(Sach.objects.filter(pk=book_mid_post.pk).exists())
        self.assertEqual(TonKho.objects.get(sach=book_mid_post).so_luong_ton, 12)

        # Case 3: stock increased after initial read, right before conditional TonKho delete.
        book_pre_del = self._create_book("RACE-3", "9780306406157", "Sách race trước xóa tồn")
        url_3 = reverse("books:delete", kwargs={"ma_sach": book_pre_del.pk})
        token_3 = compute_book_delete_token(book_pre_del)

        def bump_before_ton_kho_delete(target_book):
            cong_ton_kho({target_book.pk: 3})
            return build_book_snapshot(target_book)

        with patch(
            "apps.books.services.build_book_snapshot",
            side_effect=bump_before_ton_kho_delete,
        ):
            with self.assertRaises(BookDeleteBlockedError) as exc_ctx_3:
                delete_book(book_pre_del, user=self.admin_user, expected_token=token_3)
            post_3 = self.client.post(url_3, {"confirm_token": token_3})
        self.assertEqual(str(exc_ctx_3.exception), "Không thể xóa: sách còn 3 cuốn tồn kho.")
        self.assertEqual(exc_ctx_3.exception.stock_quantity, 3)
        self.assertEqual(post_3.status_code, 200)
        # Because the simulated in-transaction bump rolls back to 0 on exit, the
        # re-rendered page reflects the real post-rollback DB stock (0) consistently.
        self.assertEqual(self._extract_stock_dd(post_3), "0")
        self.assertFalse(post_3.context["is_blocked"])
        self.assertContains(post_3, DELETE_STALE_MESSAGE)
        self.assertNotContains(post_3, "3 cuốn")
        self.assertTrue(Sach.objects.filter(pk=book_pre_del.pk).exists())
        self.assertEqual(TonKho.objects.get(sach=book_pre_del).so_luong_ton, 0)

        # Case 4: missing TonKho row reappears concurrently and triggers ProtectedError.
        book_protected = self._create_book("RACE-4", "9780321125217", "Sách race ProtectedError")
        TonKho.objects.filter(sach=book_protected).delete()
        url_4 = reverse("books:delete", kwargs={"ma_sach": book_protected.pk})
        token_4 = compute_book_delete_token(book_protected)
        with patch.object(
            Sach,
            "delete",
            side_effect=ProtectedError(
                "protected", {TonKho(sach=book_protected, so_luong_ton=4)}
            ),
        ):
            with self.assertRaises(BookDeleteBlockedError) as exc_ctx_4:
                delete_book(book_protected, user=self.admin_user, expected_token=token_4)
            post_4 = self.client.post(url_4, {"confirm_token": token_4})
        self.assertEqual(str(exc_ctx_4.exception), "Không thể xóa: sách còn 4 cuốn tồn kho.")
        self.assertEqual(exc_ctx_4.exception.stock_quantity, 4)
        self.assertEqual(post_4.status_code, 200)
        self.assertEqual(self._extract_stock_dd(post_4), "0")
        self.assertFalse(post_4.context["is_blocked"])
        self.assertContains(post_4, DELETE_STALE_MESSAGE)
        self.assertNotContains(post_4, "4 cuốn")
        self.assertTrue(Sach.objects.filter(pk=book_protected.pk).exists())
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_other_references_still_block_and_protected_error_rolls_back_ton_kho(self):
        self.client.force_login(self.admin_user)
        book = self._create_book("REF-01", "9780140449136", "Sách có tham chiếu")
        delete_url = reverse("books:delete", kwargs={"ma_sach": book.pk})
        token = compute_book_delete_token(book)

        class FakeInvoiceLine:
            _base_manager = SimpleNamespace(
                filter=lambda **kwargs: SimpleNamespace(exists=lambda: kwargs.get("sach") == book)
            )
            _meta = SimpleNamespace(
                verbose_name_plural="chi tiết hóa đơn",
                db_table="chi_tiet_hoa_don",
            )

        fake_relation = SimpleNamespace(
            many_to_many=False,
            related_model=FakeInvoiceLine,
            field=SimpleNamespace(name="sach", unique=False),
        )
        original_relations = Sach._meta.related_objects
        with patch.dict(
            Sach._meta.__dict__,
            {"related_objects": original_relations + (fake_relation,)},
        ):
            self.assertEqual(get_delete_blockers(book), ["chi tiết hóa đơn"])
            get_zero = self.client.get(delete_url)
            self.assertContains(get_zero, DELETE_BLOCKED_MESSAGE)
            post_zero = self.client.post(delete_url, {"confirm_token": token})
            self.assertContains(post_zero, DELETE_BLOCKED_MESSAGE)

            cong_ton_kho({book.pk: 5})
            combined_msg = "Không thể xóa: sách còn 5 cuốn tồn kho và dữ liệu nghiệp vụ liên quan."
            self.assertEqual(get_delete_blockers(book), ["Tồn kho", "chi tiết hóa đơn"])
            get_both = self.client.get(delete_url)
            self.assertContains(get_both, combined_msg)
            post_both = self.client.post(delete_url, {"confirm_token": token})
            self.assertContains(post_both, combined_msg)

        # ProtectedError from another PROTECT relation rolls back the TonKho deletion too.
        book_zero = self._create_book("REF-02", "9780140449266", "Sách rollback tồn kho")
        zero_url = reverse("books:delete", kwargs={"ma_sach": book_zero.pk})
        zero_token = compute_book_delete_token(book_zero)
        with patch.object(Sach, "delete", side_effect=ProtectedError("protected", set())):
            res = self.client.post(zero_url, {"confirm_token": zero_token})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, DELETE_BLOCKED_MESSAGE)
        self.assertTrue(Sach.objects.filter(pk=book_zero.pk).exists())
        self.assertTrue(TonKho.objects.filter(sach=book_zero, so_luong_ton=0).exists())
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def _assert_delete_button_state(self, response, *, disabled: bool) -> None:
        match = re.search(
            r"<button\b([^>]*)>\s*Xác nhận xóa\s*</button>",
            response.content.decode("utf-8"),
        )
        self.assertIsNotNone(match, "Expected delete submit button to be rendered.")
        has_disabled = bool(re.search(r"\bdisabled\b", match.group(1)))
        self.assertEqual(has_disabled, disabled)

    def test_delete_get_uses_single_stock_read_when_stock_changes_mid_request(self):
        self.client.force_login(self.admin_user)
        book_zero = self._create_book("CON-G1", "9780140449136", "Sách GET nhất quán 0")
        url_zero = reverse("books:delete", kwargs={"ma_sach": book_zero.pk})

        with CaptureQueriesContext(connection) as queries:
            plain_res = self.client.get(url_zero)
        self.assertEqual(plain_res.status_code, 200)
        ton_kho_queries = [q for q in queries if "ton_kho" in q["sql"]]
        self.assertEqual(len(ton_kho_queries), 1)

        def receive_mid_get(target_book, *, stock_quantity=None):
            cong_ton_kho({target_book.pk: 12})
            return get_delete_blockers(target_book, stock_quantity=stock_quantity)

        with patch("apps.books.views.get_delete_blockers", side_effect=receive_mid_get):
            res_zero = self.client.get(url_zero)
        self.assertEqual(res_zero.status_code, 200)
        self.assertEqual(self._extract_stock_dd(res_zero), "0")
        self.assertFalse(res_zero.context["is_blocked"])
        self.assertNotContains(res_zero, "Không thể xóa")
        self._assert_delete_button_state(res_zero, disabled=False)

        book_five = self._create_book("CON-G2", "9780140449266", "Sách GET nhất quán 5")
        cong_ton_kho({book_five.pk: 5})
        url_five = reverse("books:delete", kwargs={"ma_sach": book_five.pk})

        def receive_more_mid_get(target_book, *, stock_quantity=None):
            cong_ton_kho({target_book.pk: 7})
            return get_delete_blockers(target_book, stock_quantity=stock_quantity)

        with patch("apps.books.views.get_delete_blockers", side_effect=receive_more_mid_get):
            res_five = self.client.get(url_five)
        self.assertEqual(res_five.status_code, 200)
        self.assertEqual(self._extract_stock_dd(res_five), "5")
        self.assertTrue(res_five.context["is_blocked"])
        self.assertContains(res_five, "Không thể xóa: sách còn 5 cuốn tồn kho.")
        self.assertNotContains(res_five, "12 cuốn")
        self._assert_delete_button_state(res_five, disabled=True)

        book_reader = self._create_book("CON-G3", "9780306406157", "Sách GET patch reader")
        with patch(
            "apps.books.views.get_book_stock_quantity", side_effect=[0, 12]
        ) as mock_reader:
            res_reader = self.client.get(
                reverse("books:delete", kwargs={"ma_sach": book_reader.pk})
            )
        mock_reader.assert_called_once()
        self.assertEqual(self._extract_stock_dd(res_reader), "0")
        self.assertFalse(res_reader.context["is_blocked"])
        self.assertNotContains(res_reader, "Không thể xóa")
        self._assert_delete_button_state(res_reader, disabled=False)

    def test_delete_post_refused_rereads_current_stock_and_handles_reload_error(self):
        self.client.force_login(self.admin_user)
        book = self._create_book("CON-P1", "9780140449136", "Sách POST từ chối")
        delete_url = reverse("books:delete", kwargs={"ma_sach": book.pk})
        token = compute_book_delete_token(book)

        # Stock rises from 0 to 8 before delete_book executes.
        cong_ton_kho({book.pk: 8})
        res_8 = self.client.post(delete_url, {"confirm_token": token})
        self.assertEqual(res_8.status_code, 200)
        self.assertEqual(self._extract_stock_dd(res_8), "8")
        self.assertTrue(res_8.context["is_blocked"])
        self.assertContains(res_8, "Không thể xóa: sách còn 8 cuốn tồn kho.")
        self._assert_delete_button_state(res_8, disabled=True)

        # Stock is 8 inside delete_book, then climbs to 12 before the page re-read.
        def refuse_at_8_then_bump_to_12(target_book, *, user, expected_token):
            try:
                delete_book(target_book, user=user, expected_token=expected_token)
            except BookDeleteBlockedError:
                cong_ton_kho({target_book.pk: 4})
                raise

        with patch("apps.books.views.delete_book", side_effect=refuse_at_8_then_bump_to_12):
            res_12 = self.client.post(delete_url, {"confirm_token": token})
        self.assertEqual(res_12.status_code, 200)
        self.assertEqual(self._extract_stock_dd(res_12), "12")
        self.assertTrue(res_12.context["is_blocked"])
        self.assertContains(res_12, "Không thể xóa: sách còn 12 cuốn tồn kho.")
        self.assertNotContains(res_12, "8 cuốn")
        self._assert_delete_button_state(res_12, disabled=True)

        # Stock is 12 inside delete_book, then drops to 0 before the page re-read.
        def refuse_at_12_then_clear(target_book, *, user, expected_token):
            try:
                delete_book(target_book, user=user, expected_token=expected_token)
            except BookDeleteBlockedError:
                tru_ton_kho({target_book.pk: 12})
                raise

        with patch("apps.books.views.delete_book", side_effect=refuse_at_12_then_clear):
            res_0 = self.client.post(delete_url, {"confirm_token": token})
        self.assertEqual(res_0.status_code, 200)
        self.assertEqual(self._extract_stock_dd(res_0), "0")
        self.assertFalse(res_0.context["is_blocked"])
        self.assertContains(res_0, DELETE_STALE_MESSAGE)
        self.assertNotContains(res_0, "12 cuốn")
        self._assert_delete_button_state(res_0, disabled=False)

        # Re-read fails after refusal -> show refusal + load error and do not offer delete.
        cong_ton_kho({book.pk: 6})
        with patch(
            "apps.books.views._load_delete_page_state",
            side_effect=DatabaseError("read failed"),
        ):
            res_err = self.client.post(delete_url, {"confirm_token": token})
        self.assertEqual(res_err.status_code, 200)
        self.assertIsNone(res_err.context["book"])
        self.assertContains(res_err, "Không thể xóa: sách còn 6 cuốn tồn kho.")
        self.assertContains(res_err, LOAD_ERROR_MESSAGE)
        self.assertNotContains(res_err, "Xác nhận xóa")

    def test_delete_post_database_and_stale_errors_reread_current_stock(self):
        self.client.force_login(self.admin_user)
        book = self._create_book("CON-DB", "9780140449136", "Sách POST lỗi DB")
        delete_url = reverse("books:delete", kwargs={"ma_sach": book.pk})
        token = self.client.get(delete_url).context["confirm_token"]

        def lock_after_receipt(target_book, *, user, expected_token):
            cong_ton_kho({target_book.pk: 12})
            raise OperationalError("database is locked")

        with patch("apps.books.views.delete_book", side_effect=lock_after_receipt):
            db_res = self.client.post(delete_url, {"confirm_token": token})
        self.assertEqual(db_res.status_code, 200)
        self.assertContains(db_res, SAVE_ERROR_MESSAGE, count=1)
        self.assertEqual(self._extract_stock_dd(db_res), "12")
        self.assertTrue(db_res.context["is_blocked"])
        self.assertContains(db_res, "Không thể xóa: sách còn 12 cuốn tồn kho.")
        self._assert_delete_button_state(db_res, disabled=True)

        with (
            patch(
                "apps.books.views.delete_book",
                side_effect=OperationalError("database is locked"),
            ),
            patch(
                "apps.books.views._load_delete_page_state",
                side_effect=DatabaseError("still locked"),
            ),
        ):
            db_reload_err = self.client.post(delete_url, {"confirm_token": token})
        self.assertEqual(db_reload_err.status_code, 200)
        self.assertIsNone(db_reload_err.context["book"])
        self.assertContains(db_reload_err, SAVE_ERROR_MESSAGE, count=1)
        self.assertNotContains(db_reload_err, "Xác nhận xóa")

        with patch(
            "apps.books.views.delete_book",
            side_effect=BookDeleteStaleError(DELETE_STALE_MESSAGE),
        ):
            stale_res = self.client.post(delete_url, {"confirm_token": token})
        self.assertEqual(stale_res.status_code, 200)
        self.assertContains(stale_res, DELETE_STALE_MESSAGE)
        self.assertEqual(self._extract_stock_dd(stale_res), "12")
        self.assertTrue(stale_res.context["is_blocked"])
        self.assertContains(stale_res, "Không thể xóa: sách còn 12 cuốn tồn kho.")
        self._assert_delete_button_state(stale_res, disabled=True)

        with (
            patch(
                "apps.books.views.delete_book",
                side_effect=BookDeleteStaleError(DELETE_STALE_MESSAGE),
            ),
            patch(
                "apps.books.views._load_delete_page_state",
                side_effect=DatabaseError("reload fail"),
            ),
        ):
            stale_reload_err = self.client.post(delete_url, {"confirm_token": token})
        self.assertEqual(stale_reload_err.status_code, 200)
        self.assertIsNone(stale_reload_err.context["book"])
        self.assertContains(stale_reload_err, DELETE_STALE_MESSAGE)
        self.assertContains(stale_reload_err, LOAD_ERROR_MESSAGE)
        self.assertNotContains(stale_reload_err, "Xác nhận xóa")


class BookUiRedesignTests(TestCase):
    """Server-render tests for the redesigned book UI, filters, badges, and error summaries."""

    @classmethod
    def setUpTestData(cls):
        def make_user(username, roles):
            user = User.objects.create_user(username=username, password="Password@123")
            for role_name in roles:
                group, _ = Group.objects.get_or_create(name=role_name)
                user.groups.add(group)
            return user

        cls.admin_user = make_user("ui_bk_admin", (ADMIN,))
        cls.sales_user = make_user("ui_bk_sales", (SALES,))
        cls.inv_user = make_user("ui_bk_inv", (INVENTORY,))

        cls.nxb = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="UI-NXB", ten_nha_xuat_ban="NXB Trẻ"
        )
        cls.tg = TacGia.objects.create(
            ma_tac_gia="UI-TG", ten_tac_gia="Nguyễn Nhật Ánh"
        )
        cls.tl = TheLoai.objects.create(
            ma_the_loai="UI-TL", ten_the_loai="Văn học Việt Nam"
        )

        cls.active_in_stock = Sach.objects.create(
            ma_sach="UI-001",
            isbn="9786047100001",
            ten_sach="Mắt biếc bản mới",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=110000,
            nha_xuat_ban=cls.nxb,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
        )
        cls.active_in_stock.tac_gia.add(cls.tg)
        cls.active_in_stock.the_loai.add(cls.tl)
        cong_ton_kho({cls.active_in_stock.pk: 15})

        cls.active_out_of_stock = Sach.objects.create(
            ma_sach="UI-002",
            isbn="9786047100002",
            ten_sach="Kính vạn hoa",
            nam_xuat_ban=2022,
            gia_ban_hien_hanh=95000,
            nha_xuat_ban=cls.nxb,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH,
        )
        cls.active_out_of_stock.tac_gia.add(cls.tg)
        cls.active_out_of_stock.the_loai.add(cls.tl)

        cls.discontinued_book = Sach.objects.create(
            ma_sach="UI-003",
            isbn="9786047100003",
            ten_sach="Số đỏ tái bản cũ",
            nam_xuat_ban=2019,
            gia_ban_hien_hanh=68000,
            nha_xuat_ban=cls.nxb,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
        )
        cls.discontinued_book.tac_gia.add(cls.tg)
        cls.discontinued_book.the_loai.add(cls.tl)

    def test_progressive_filters_open_state_count_clear_and_combine_labels(self):
        self.client.force_login(self.admin_user)
        for url_name in ("books:search", "books:manage_list"):
            url = reverse(url_name)
            with self.subTest(url_name=url_name, state="unfiltered"):
                res = self.client.get(url)
                html = res.content.decode("utf-8")
                self.assertIn("Bộ lọc khác", html)
                self.assertIn("Khớp tất cả điều kiện", html)
                self.assertIn("Khớp một trong các điều kiện", html)
                self.assertNotIn("Tất cả (AND)", html)
                self.assertNotIn("Bất kỳ (OR)", html)
                self.assertIn('value="AND"', html)
                self.assertIn('value="OR"', html)
                self.assertNotIn("Xóa bộ lọc", html)
                self.assertNotIn("Xóa điều kiện", html)
                # "Bộ lọc khác" toggle sits inside the primary filter row and has no name attribute.
                primary_block = re.search(
                    r'<div class="book-filter-primary">([\s\S]*?)<div id="book-more-filters-panel"',
                    html,
                )
                self.assertIsNotNone(primary_block)
                self.assertIn("Bộ lọc khác", primary_block.group(1))
                toggle_input = re.search(
                    r"<input\b[^>]*data-more-filters-checkbox[^>]*>", html
                )
                self.assertIsNotNone(toggle_input)
                self.assertNotIn("name=", toggle_input.group(0))
                self.assertNotIn("checked", toggle_input.group(0))
                self.assertFalse(res.context["advanced_filters_open"])
                self.assertEqual(res.context["active_advanced_filter_count"], 0)
                if url_name == "books:search":
                    self.assertIn('name="sap_xep"', html)
                else:
                    self.assertNotIn('name="sap_xep"', html)

            with self.subTest(url_name=url_name, state="primary_filter_only"):
                res = self.client.get(url, {"q": "Mắt biếc"})
                self.assertTrue(res.context["has_active_filters"])
                self.assertFalse(res.context["advanced_filters_open"])
                self.assertEqual(res.context["active_advanced_filter_count"], 0)
                self.assertContains(res, "Xóa bộ lọc")
                toggle_input = re.search(
                    r"<input\b[^>]*data-more-filters-checkbox[^>]*>",
                    res.content.decode("utf-8"),
                )
                self.assertIsNotNone(toggle_input)
                self.assertNotIn("checked", toggle_input.group(0))

            with self.subTest(url_name=url_name, state="advanced_filters_active"):
                res = self.client.get(
                    url,
                    {"the_loai": self.tl.pk, "gia_tu": "50000", "ket_hop": "OR"},
                )
                self.assertTrue(res.context["has_active_filters"])
                self.assertTrue(res.context["advanced_filters_open"])
                self.assertEqual(res.context["active_advanced_filter_count"], 3)
                html = res.content.decode("utf-8")
                toggle_input = re.search(
                    r"<input\b[^>]*data-more-filters-checkbox[^>]*>", html
                )
                self.assertIsNotNone(toggle_input)
                self.assertIn("checked", toggle_input.group(0))
                self.assertContains(res, "Xóa bộ lọc")
                self.assertRegex(
                    html,
                    r'data-more-filters-count[^>]*>3</span>',
                )

            with self.subTest(url_name=url_name, state="invalid_advanced_filter"):
                res = self.client.get(url, {"gia_tu": "-10"})
                self.assertTrue(res.context["advanced_filters_open"])
                self.assertTrue(res.context["has_active_filters"])
                toggle_input = re.search(
                    r"<input\b[^>]*data-more-filters-checkbox[^>]*>",
                    res.content.decode("utf-8"),
                )
                self.assertIsNotNone(toggle_input)
                self.assertIn("checked", toggle_input.group(0))
                self.assertContains(res, "Giá từ không được nhỏ hơn 0.")

            with self.subTest(url_name=url_name, state="invalid_combine_mode_no_raw_and_or"):
                res = self.client.get(url, {"ket_hop": "XOR"})
                self.assertTrue(res.context["advanced_filters_open"])
                self.assertIn("ket_hop", res.context["form"].errors)
                err_text = " ".join(res.context["form"].errors["ket_hop"])
                self.assertIn("Kiểu kết hợp điều kiện không hợp lệ.", err_text)
                self.assertNotIn("AND", err_text)
                self.assertNotIn("OR", err_text)

        # Sales role does not get status filter, still gets keyword, sort, and Bộ lọc khác.
        self.client.force_login(self.sales_user)
        sales_res = self.client.get(reverse("books:search"))
        self.assertNotContains(sales_res, 'name="trang_thai"')
        self.assertContains(sales_res, "Bộ lọc khác")
        self.assertContains(sales_res, 'name="sap_xep"')

    def test_status_badges_dot_neutral_stock_zero_and_unknown_stock(self):
        self.client.force_login(self.admin_user)

        from django.test.signals import template_rendered

        # Lists: dot badges, neutral grey discontinued (not red), red "Hết hàng" via shared component, no "Sắp hết".
        for url_name in ("books:search", "books:manage_list"):
            badge_renders = []

            def _record_badge(sender, template, context, **kwargs):
                if template.name == "components/status_badge.html":
                    badge_renders.append(
                        (context.get("label"), context.get("variant"))
                    )

            template_rendered.connect(_record_badge)
            try:
                res = self.client.get(reverse(url_name))
            finally:
                template_rendered.disconnect(_record_badge)

            # Out-of-stock books (UI-002 and UI-003) must render "Hết hàng" specifically via
            # components/status_badge.html with variant="danger", not hand-written HTML.
            self.assertEqual(
                badge_renders.count(("Hết hàng", "danger")),
                2,
                f"{url_name} must render Hết hàng through components/status_badge.html (danger)",
            )
            html = res.content.decode("utf-8")
            self.assertIn('<span class="badge badge--dot badge--success">Đang kinh doanh</span>', html)
            self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng kinh doanh</span>', html)
            self.assertNotIn("badge--danger\">Ngừng kinh doanh", html)
            self.assertEqual(
                html.count('<span class="badge badge--dot badge--danger">Hết hàng</span>'),
                2,
            )
            self.assertNotIn("Sắp hết", html)
            # Explicit ARIA table roles for mobile card screen-reader compatibility.
            self.assertIn('role="table"', html)
            self.assertIn('role="columnheader"', html)
            self.assertIn('role="cell"', html)

        # Detail, Edit form, Delete, Discontinue all render dot status badges.
        for url, expected_badge in (
            (
                f"{reverse('books:detail', kwargs={'ma_sach': self.discontinued_book.pk})}?source=manage",
                '<span class="badge badge--dot badge--neutral">Ngừng kinh doanh</span>',
            ),
            (
                reverse("books:update", kwargs={"ma_sach": self.discontinued_book.pk}),
                '<span class="badge badge--dot badge--neutral">Ngừng kinh doanh</span>',
            ),
            (
                reverse("books:delete", kwargs={"ma_sach": self.discontinued_book.pk}),
                '<span class="badge badge--dot badge--neutral">Ngừng kinh doanh</span>',
            ),
            (
                reverse("books:discontinue", kwargs={"ma_sach": self.active_in_stock.pk}),
                '<span class="badge badge--dot badge--success">Đang kinh doanh</span>',
            ),
        ):
            with self.subTest(url=url):
                res = self.client.get(url)
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, expected_badge, html=True)
                self.assertNotContains(res, "badge--danger\">Ngừng kinh doanh")

        # Unknown stock (so_luong_ton=None, ton_kho_display="—") renders "—", not "Hết hàng".
        from django.template.loader import render_to_string
        from apps.books.forms import BookSearchForm

        unknown_row = {
            "ma_sach": "UI-UNK",
            "ten_sach": "Sách chưa rõ tồn",
            "tac_gia_display": "Tác giả X",
            "the_loai_display": "Thể loại Y",
            "nam_xuat_ban": 2025,
            "gia_ban_display": "50.000 ₫",
            "so_luong_ton": None,
            "ton_kho_display": "—",
            "trang_thai_label": "Đang kinh doanh",
            "is_discontinued": False,
            "detail_url": "/books/UI-UNK/",
        }
        rendered = render_to_string(
            "books/book_search.html",
            {
                "form": BookSearchForm(),
                "book_rows": [unknown_row],
                "page_obj": None,
                "page_items": [],
                "prev_page_url": None,
                "next_page_url": None,
                "result_count": 1,
                "show_results": True,
                "is_search": False,
                "has_custom_sort": False,
                "sort_label": "",
                "empty_message": "",
                "load_error": "",
                "load_error_messages": [],
                "has_active_filters": False,
                "advanced_filters_open": False,
                "active_advanced_filter_count": 0,
            },
        )
        self.assertIn(">—</td>", re.sub(r"\s+", "", rendered))
        self.assertNotIn("Hết hàng", rendered)

    def test_solid_red_buttons_only_on_final_destructive_confirmation_steps(self):
        self.client.force_login(self.admin_user)
        solid_danger_re = re.compile(r'class="[^"]*\bbtn--danger\b(?!-outline)')

        # List, detail (with delete link), and form pages must NOT have solid red buttons.
        for url in (
            reverse("books:search"),
            reverse("books:manage_list"),
            f"{reverse('books:detail', kwargs={'ma_sach': self.active_out_of_stock.pk})}?source=manage",
            reverse("books:create"),
            reverse("books:update", kwargs={"ma_sach": self.active_out_of_stock.pk}),
        ):
            with self.subTest(non_confirm_url=url):
                res = self.client.get(url)
                self.assertEqual(res.status_code, 200)
                self.assertIsNone(solid_danger_re.search(res.content.decode("utf-8")))

        # Detail page uses outline danger for the delete navigation button.
        detail_res = self.client.get(
            f"{reverse('books:detail', kwargs={'ma_sach': self.active_out_of_stock.pk})}?source=manage"
        )
        self.assertContains(detail_res, "btn--danger-outline")

        # Final confirm pages keep solid red submit buttons.
        delete_res = self.client.get(
            reverse("books:delete", kwargs={"ma_sach": self.active_out_of_stock.pk})
        )
        self.assertIsNotNone(solid_danger_re.search(delete_res.content.decode("utf-8")))

        disc_res = self.client.get(
            reverse("books:discontinue", kwargs={"ma_sach": self.active_in_stock.pk})
        )
        self.assertIsNotNone(solid_danger_re.search(disc_res.content.decode("utf-8")))

    def test_book_form_and_discontinue_error_summaries_link_pickers_with_single_alert(self):
        self.client.force_login(self.admin_user)

        create_res = self.client.post(
            reverse("books:create"),
            {"ten_sach": "", "mo_ta": "Giữ lại mô tả"},
        )
        self.assertEqual(create_res.status_code, 200)
        html = create_res.content.decode("utf-8")
        self.assertIn("Vui lòng kiểm tra 7 mục bên dưới", html)
        self.assertIn("data-error-summary-autofocus", html)
        self.assertIn('role="group"', html)
        self.assertIn('tabindex="-1"', html)
        for target_id in (
            "id_ten_sach",
            "id_isbn",
            "id_nam_xuat_ban",
            "id_gia_ban_hien_hanh",
            "id_tac_gia_0",
            "id_the_loai_0",
            "id_nha_xuat_ban",
        ):
            self.assertIn(f'href="#{target_id}"', html)
            self.assertIn(f'id="{target_id}"', html)
        self.assertLessEqual(html.count('role="alert"'), 1)
        self.assertIn("Giữ lại mô tả", html)

        # Discontinue form failed submit has at most one role="alert" and links to #id_ly_do.
        disc_url = reverse("books:discontinue", kwargs={"ma_sach": self.active_in_stock.pk})
        token = self.client.get(disc_url).context["form"]["book_token"].value()
        disc_post = self.client.post(disc_url, {"book_token": token, "ly_do": ""})
        self.assertEqual(disc_post.status_code, 200)
        disc_html = disc_post.content.decode("utf-8")
        self.assertIn("Vui lòng kiểm tra 1 mục bên dưới", disc_html)
        self.assertIn('href="#id_ly_do"', disc_html)
        self.assertIn('id="id_ly_do"', disc_html)
        self.assertIn('role="group"', disc_html)
        self.assertIn("data-error-summary-autofocus", disc_html)
        self.assertLessEqual(disc_html.count('role="alert"'), 1)

    def test_book_detail_and_not_found_titles_and_copy_match_origin(self):
        detail_url = reverse("books:detail", kwargs={"ma_sach": self.active_in_stock.pk})
        missing_detail_url = reverse("books:detail", kwargs={"ma_sach": "KHONG-CO-404"})
        manage_list_url = reverse("books:manage_list")
        search_url = reverse("books:search")

        # Admin opening from "Quản lý sách" gets "Quản lý sách" title and manage back-list copy.
        self.client.force_login(self.admin_user)
        manage_detail = self.client.get(f"{detail_url}?source=manage")
        self.assertContains(
            manage_detail,
            f"<title>{self.active_in_stock.ten_sach} | Quản lý sách | Quản lý Nhà sách</title>",
            html=True,
        )
        search_detail = self.client.get(detail_url)
        self.assertContains(
            search_detail,
            f"<title>{self.active_in_stock.ten_sach} | Tra cứu sách | Quản lý Nhà sách</title>",
            html=True,
        )

        # Missing book opened from manage flow -> title and description refer to manage list.
        manage_missing = self.client.get(f"{missing_detail_url}?source=manage&q=test")
        self.assertEqual(manage_missing.status_code, 404)
        self.assertContains(
            manage_missing,
            "<title>Không tìm thấy sách | Quản lý sách | Quản lý Nhà sách</title>",
            status_code=404,
            html=True,
        )
        self.assertContains(manage_missing, "quay lại danh sách quản lý sách.", status_code=404)
        self.assertNotContains(manage_missing, "danh sách tra cứu", status_code=404)
        self.assertContains(manage_missing, f'href="{manage_list_url}?q=test"', status_code=404)

        # Missing book on management routes (edit/discontinue/delete) also uses "Quản lý sách".
        for route_name in ("books:update", "books:discontinue", "books:delete"):
            with self.subTest(route_name=route_name):
                res = self.client.get(reverse(route_name, kwargs={"ma_sach": "KHONG-CO-404"}))
                self.assertEqual(res.status_code, 404)
                self.assertContains(
                    res,
                    "<title>Không tìm thấy sách | Quản lý sách | Quản lý Nhà sách</title>",
                    status_code=404,
                    html=True,
                )
                self.assertContains(res, "quay lại danh sách quản lý sách.", status_code=404)
                self.assertContains(res, f'href="{manage_list_url}"', status_code=404)

        # Missing book opened from search flow -> title and description refer to search list.
        search_missing = self.client.get(f"{missing_detail_url}?q=test")
        self.assertEqual(search_missing.status_code, 404)
        self.assertContains(
            search_missing,
            "<title>Không tìm thấy sách | Tra cứu sách | Quản lý Nhà sách</title>",
            status_code=404,
            html=True,
        )
        self.assertContains(search_missing, "quay lại danh sách tra cứu.", status_code=404)
        self.assertContains(search_missing, f'href="{search_url}?q=test"', status_code=404)

        # Inventory staff also sees "Quản lý sách" when opening from manage flow.
        self.client.force_login(self.inv_user)
        inv_detail = self.client.get(f"{detail_url}?source=manage")
        self.assertContains(
            inv_detail,
            f"<title>{self.active_in_stock.ten_sach} | Quản lý sách | Quản lý Nhà sách</title>",
            html=True,
        )
        inv_missing = self.client.get(f"{missing_detail_url}?source=manage")
        self.assertEqual(inv_missing.status_code, 404)
        self.assertContains(
            inv_missing,
            "<title>Không tìm thấy sách | Quản lý sách | Quản lý Nhà sách</title>",
            status_code=404,
            html=True,
        )
        self.assertContains(inv_missing, "quay lại danh sách quản lý sách.", status_code=404)

        # Sales staff cannot open manage list: ?source=manage falls back to search list & title.
        self.client.force_login(self.sales_user)
        sales_detail = self.client.get(f"{detail_url}?source=manage")
        self.assertContains(
            sales_detail,
            f"<title>{self.active_in_stock.ten_sach} | Tra cứu sách | Quản lý Nhà sách</title>",
            html=True,
        )
        sales_missing = self.client.get(f"{missing_detail_url}?source=manage")
        self.assertEqual(sales_missing.status_code, 404)
        self.assertContains(
            sales_missing,
            "<title>Không tìm thấy sách | Tra cứu sách | Quản lý Nhà sách</title>",
            status_code=404,
            html=True,
        )
        self.assertContains(sales_missing, "quay lại danh sách tra cứu.", status_code=404)
        self.assertContains(sales_missing, f'href="{search_url}"', status_code=404)




