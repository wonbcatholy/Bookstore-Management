from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.search import format_vnd, normalize_search_text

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
        call_command("seed_data")

        self.assertEqual(Sach.objects.count(), 2)
        self.assertEqual(TacGia.objects.count(), 2)
        self.assertEqual(TheLoai.objects.count(), 2)
        self.assertEqual(NhaXuatBan.objects.count(), 1)
        self.assertEqual(SachTacGia.objects.count(), 2)
        self.assertEqual(SachTheLoai.objects.count(), 2)

    # TC-14
    def test_seed_data_no_duplicates(self):
        call_command("seed_data")
        call_command("seed_data")

        self.assertEqual(Sach.objects.count(), 2)
        self.assertEqual(TacGia.objects.count(), 2)
        self.assertEqual(TheLoai.objects.count(), 2)
        self.assertEqual(NhaXuatBan.objects.count(), 1)
        self.assertEqual(SachTacGia.objects.count(), 2)
        self.assertEqual(SachTheLoai.objects.count(), 2)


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

    def test_table_columns_formatting_stock_placeholder_and_links(self):
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse("books:search"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "books/book_search.html")

        for header in (
            "Mã sách",
            "Tên sách",
            "Tác giả",
            "Thể loại",
            "Giá bán",
            "Số lượng tồn",
            "Trạng thái",
        ):
            self.assertContains(response, header)

        self.assertContains(response, "Nguyễn Minh, Trần Ngọc Lan")
        self.assertContains(response, "Thể loại cũ, Văn học")
        self.assertContains(response, "80.000 ₫")
        self.assertContains(response, "120.000 ₫")
        self.assertContains(response, "—")
        self.assertContains(
            response, reverse("books:detail", kwargs={"ma_sach": "BK-001"})
        )
        self.assertContains(response, "Xóa điều kiện")

    def test_default_list_capped_at_20_desc_and_search_uncapped(self):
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
        self.assertEqual(len(default_codes), 20)
        self.assertEqual(default_codes, [f"BK-{idx:03d}" for idx in range(29, 9, -1)])

        # Blank params behave like default list.
        blank_res = self.client.get(
            reverse("books:search"),
            {"q": "   ", "the_loai": "", "gia_tu": "", "gia_den": "", "ket_hop": "AND"},
        )
        self.assertEqual(self._result_codes(blank_res), default_codes)

        # Active search condition is not capped at 20.
        search_res = self.client.get(reverse("books:search"), {"q": "hang loat"})
        self.assertEqual(len(self._result_codes(search_res)), 25)

    def test_search_avoids_n_plus_one_queries(self):
        self.client.force_login(self.admin_user)
        with self.assertNumQueries(7):
            # session, user, auth_group, the_loai, sach+nxb, tac_gia prefetch, the_loai prefetch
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

        with self.assertNumQueries(7):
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
                    self.assertEqual(res.context["form"][key].value(), value)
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
            "—",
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

