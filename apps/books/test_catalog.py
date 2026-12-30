"""Tests for CN08 – Quản lý danh mục sách (Thể loại, Tác giả, Nhà xuất bản)."""

from datetime import datetime, timezone as dt_timezone
import json
import re
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, IntegrityError
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase
from django.urls import resolve, reverse

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books import catalog_views
from apps.books.catalog_services import (
    AUDIT_ACTION_DELETE,
    AUDIT_ACTION_DISCONTINUE,
    AUDIT_ACTION_REACTIVATE,
    CATALOG_LOAD_ERROR_MESSAGE,
    CATALOG_NOT_FOUND_MESSAGE,
    CATALOG_SPECS,
    EMPTY_CATALOG_MESSAGE,
    NO_MATCH_CATALOG_MESSAGE,
    SAVE_ERROR_MESSAGE,
    compute_catalog_delete_token,
    compute_catalog_identity_token,
    create_catalog_item,
    generate_next_catalog_code,
    get_catalog_delete_blockers,
    get_catalog_spec,
)
from apps.books.forms import BookForm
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
from apps.common.models import NhatKyThaoTac

User = get_user_model()


def _extract_hidden_input(response, name: str) -> str:
    html_body = response.content.decode("utf-8")
    for match in re.finditer(r"<input\b[^>]*>", html_body):
        tag = match.group(0)
        if f'name="{name}"' in tag:
            val_match = re.search(r'value="([^"]*)"', tag)
            if val_match is not None:
                return val_match.group(1)
    raise AssertionError(f"Hidden input {name!r} not found in response.")


def _make_user(username: str, roles=(), **extra_fields):
    user = User.objects.create_user(
        username=username, password="Password@123", **extra_fields
    )
    for role in roles:
        user.groups.add(Group.objects.get(name=role))
    return user


def _make_book(
    code: str,
    isbn: str,
    *,
    publisher: NhaXuatBan,
    authors=(),
    categories=(),
    status: str = TrangThaiKinhDoanh.DANG_KINH_DOANH,
) -> Sach:
    book = Sach.objects.create(
        ma_sach=code,
        isbn=isbn,
        ten_sach=f"Sách {code}",
        nam_xuat_ban=2024,
        gia_ban_hien_hanh=75000,
        trang_thai_kinh_doanh=status,
        nha_xuat_ban=publisher,
    )
    for author in authors:
        SachTacGia.objects.create(sach=book, tac_gia=author)
    for category in categories:
        SachTheLoai.objects.create(sach=book, the_loai=category)
    return book


class CatalogRoutingAndNavigationTests(TestCase):
    def setUp(self):
        self.admin = _make_user("cat_nav_admin", roles=(ADMIN,))
        self.inventory = _make_user("cat_nav_inv", roles=(INVENTORY,))
        self.sales = _make_user("cat_nav_sales", roles=(SALES,))

    def test_catalog_routes_take_precedence_over_book_detail_catch_all(self):
        self.assertIs(resolve("/books/catalog/").func, catalog_views.catalog_index)
        self.assertIs(
            resolve("/books/catalog/the-loai/").func, catalog_views.catalog_list
        )
        self.assertIs(
            resolve("/books/catalog/the-loai/add/").func, catalog_views.catalog_create
        )
        self.assertIs(
            resolve("/books/catalog/the-loai/TL01/").func, catalog_views.catalog_detail
        )
        self.assertIs(
            resolve("/books/catalog/the-loai/TL01/edit/").func,
            catalog_views.catalog_update,
        )
        self.assertIs(
            resolve("/books/catalog/the-loai/TL01/discontinue/").func,
            catalog_views.catalog_discontinue,
        )
        self.assertIs(
            resolve("/books/catalog/the-loai/TL01/reactivate/").func,
            catalog_views.catalog_reactivate,
        )
        self.assertIs(
            resolve("/books/catalog/the-loai/TL01/delete/").func,
            catalog_views.catalog_delete,
        )

    def test_index_redirects_to_first_group_and_sidebar_marks_catalog_active(self):
        for user in (self.admin, self.inventory):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(reverse("books:catalog_index"))
                expected = reverse(
                    "books:catalog_list", kwargs={"group": "the-loai"}
                )
                self.assertRedirects(response, expected)

                follow = self.client.get(expected)
                active_slugs = [
                    item["slug"]
                    for section in follow.context["nav_sections"]
                    for item in section["items"]
                    if item["is_active"]
                ]
                self.assertEqual(active_slugs, ["catalog"])

    def test_old_placeholder_returns_404_for_authorized_user(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("module_placeholder", kwargs={"slug": "catalog"})
        )
        self.assertEqual(response.status_code, 404)

    def test_unknown_group_returns_404_for_viewers_and_403_for_sales(self):
        url = reverse("books:catalog_list", kwargs={"group": "khong-ton-tai"})
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 404)

        self.client.force_login(self.inventory)
        self.assertEqual(self.client.get(url).status_code, 404)

        self.client.force_login(self.sales)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_book_detail_route_still_works_alongside_catalog(self):
        pub = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="Kim Đồng")
        _make_book("S000001", "9780306406157", publisher=pub)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("books:detail", kwargs={"ma_sach": "S000001"}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sách S000001")


class CatalogPermissionMatrixTests(TestCase):
    def setUp(self):
        self.admin = _make_user("perm_admin", roles=(ADMIN,))
        self.superuser = User.objects.create_superuser(
            username="perm_super", email="super@example.com", password="Password@123"
        )
        self.inventory = _make_user("perm_inv", roles=(INVENTORY,))
        self.sales = _make_user("perm_sales", roles=(SALES,))
        self.no_role = _make_user("perm_none")

        self.category = TheLoai.objects.create(
            ma_the_loai="TL01", ten_the_loai="Văn học"
        )
        self.author = TacGia.objects.create(
            ma_tac_gia="TG001", ten_tac_gia="Nguyễn Nhật Ánh"
        )
        self.publisher = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="NXB Trẻ"
        )
        self.inactive_publisher = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB02",
            ten_nha_xuat_ban="NXB Cũ",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )
        self.codes = {
            "the-loai": "TL01",
            "tac-gia": "TG001",
            "nha-xuat-ban": "NXB01",
        }

    def _all_urls_for_group(self, group: str, code: str) -> list[tuple[str, str]]:
        return [
            ("list", reverse("books:catalog_list", kwargs={"group": group})),
            (
                "detail",
                reverse("books:catalog_detail", kwargs={"group": group, "code": code}),
            ),
            ("create", reverse("books:catalog_create", kwargs={"group": group})),
            (
                "update",
                reverse("books:catalog_update", kwargs={"group": group, "code": code}),
            ),
            (
                "discontinue",
                reverse(
                    "books:catalog_discontinue", kwargs={"group": group, "code": code}
                ),
            ),
            (
                "reactivate",
                reverse(
                    "books:catalog_reactivate", kwargs={"group": group, "code": code}
                ),
            ),
            (
                "delete",
                reverse("books:catalog_delete", kwargs={"group": group, "code": code}),
            ),
        ]

    def test_anonymous_users_redirect_to_login(self):
        login_url = reverse("login")
        urls = [reverse("books:catalog_index")] + [
            url
            for group, code in self.codes.items()
            for _kind, url in self._all_urls_for_group(group, code)
        ]
        for url in urls:
            with self.subTest(method="GET", url=url):
                response = self.client.get(url)
                self.assertRedirects(
                    response, f"{login_url}?next={url}", fetch_redirect_response=False
                )
            with self.subTest(method="POST", url=url):
                response = self.client.post(url, {"ten": "Hack", "ly_do": "Hack"})
                self.assertRedirects(
                    response, f"{login_url}?next={url}", fetch_redirect_response=False
                )

    def test_sales_and_no_role_get_403_on_every_get_and_post(self):
        urls = [reverse("books:catalog_index")] + [
            url
            for group, code in self.codes.items()
            for _kind, url in self._all_urls_for_group(group, code)
        ]
        for user in (self.sales, self.no_role):
            self.client.force_login(user)
            for url in urls:
                for method in ("get", "post"):
                    with self.subTest(user=user.username, method=method, url=url):
                        response = getattr(self.client, method)(
                            url, {"ten": "Bị chặn", "ly_do": "Bị chặn"}
                        )
                        self.assertEqual(response.status_code, 403)
                        self.assertTemplateUsed(response, "403.html")

        self.assertEqual(TheLoai.objects.count(), 1)
        self.assertEqual(TacGia.objects.count(), 1)
        self.assertEqual(NhaXuatBan.objects.count(), 2)
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_inventory_has_view_only_access_for_publishers(self):
        self.client.force_login(self.inventory)

        list_res = self.client.get(
            reverse("books:catalog_list", kwargs={"group": "nha-xuat-ban"})
        )
        self.assertEqual(list_res.status_code, 200)
        self.assertContains(list_res, "NXB Trẻ")
        self.assertContains(list_res, "Chỉ xem")
        self.assertContains(list_res, "Xem")
        self.assertNotContains(list_res, "/nha-xuat-ban/add/")
        self.assertNotContains(list_res, "/edit/")
        self.assertNotContains(list_res, "/discontinue/")
        self.assertNotContains(list_res, "/reactivate/")
        self.assertNotContains(list_res, "/delete/")

        detail_res = self.client.get(
            reverse(
                "books:catalog_detail",
                kwargs={"group": "nha-xuat-ban", "code": "NXB01"},
            )
        )
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, "NXB Trẻ")
        self.assertNotContains(detail_res, "/edit/")
        self.assertNotContains(detail_res, "/discontinue/")
        self.assertNotContains(detail_res, "/reactivate/")
        self.assertNotContains(detail_res, "/delete/")

        forbidden_urls = [
            reverse("books:catalog_create", kwargs={"group": "nha-xuat-ban"}),
            reverse(
                "books:catalog_update",
                kwargs={"group": "nha-xuat-ban", "code": "NXB01"},
            ),
            reverse(
                "books:catalog_update",
                kwargs={"group": "nha-xuat-ban", "code": "NXB999"},
            ),
            reverse(
                "books:catalog_discontinue",
                kwargs={"group": "nha-xuat-ban", "code": "NXB01"},
            ),
            reverse(
                "books:catalog_reactivate",
                kwargs={"group": "nha-xuat-ban", "code": "NXB02"},
            ),
            reverse(
                "books:catalog_delete",
                kwargs={"group": "nha-xuat-ban", "code": "NXB01"},
            ),
        ]
        for url in forbidden_urls:
            for method in ("get", "post"):
                with self.subTest(method=method, url=url):
                    response = getattr(self.client, method)(
                        url, {"ten": "Đổi trái phép", "ly_do": "Trái phép"}
                    )
                    self.assertEqual(response.status_code, 403)

        self.publisher.refresh_from_db()
        self.inactive_publisher.refresh_from_db()
        self.assertEqual(self.publisher.ten_nha_xuat_ban, "NXB Trẻ")
        self.assertEqual(
            self.publisher.trang_thai_su_dung, TrangThaiSuDung.DANG_SU_DUNG
        )
        self.assertEqual(
            self.inactive_publisher.trang_thai_su_dung, TrangThaiSuDung.NGUNG_SU_DUNG
        )
        self.assertEqual(NhaXuatBan.objects.count(), 2)
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_inventory_can_manage_categories_and_authors(self):
        self.client.force_login(self.inventory)
        for group, new_name, expected_code in (
            ("the-loai", "Khoa học", "TL02"),
            ("tac-gia", "Nam Cao", "TG002"),
        ):
            with self.subTest(group=group):
                list_res = self.client.get(
                    reverse("books:catalog_list", kwargs={"group": group})
                )
                self.assertEqual(list_res.status_code, 200)
                self.assertContains(list_res, f"/{group}/add/")
                self.assertContains(list_res, "/edit/")
                self.assertContains(list_res, "/discontinue/")
                self.assertContains(list_res, "/delete/")

                create_res = self.client.post(
                    reverse("books:catalog_create", kwargs={"group": group}),
                    {"ten": new_name, "mo_ta": "Mô tả"},
                )
                self.assertRedirects(
                    create_res,
                    reverse(
                        "books:catalog_detail",
                        kwargs={"group": group, "code": expected_code},
                    ),
                )
                disc_url = reverse(
                    "books:catalog_discontinue",
                    kwargs={"group": group, "code": expected_code},
                )
                disc_token = _extract_hidden_input(
                    self.client.get(disc_url), "catalog_token"
                )
                discontinue_res = self.client.post(
                    disc_url, {"ly_do": "Tạm ngừng", "catalog_token": disc_token}
                )
                self.assertEqual(discontinue_res.status_code, 302)
                react_url = reverse(
                    "books:catalog_reactivate",
                    kwargs={"group": group, "code": expected_code},
                )
                react_token = _extract_hidden_input(
                    self.client.get(react_url), "catalog_token"
                )
                reactivate_res = self.client.post(
                    react_url, {"ly_do": "Dùng lại", "catalog_token": react_token}
                )
                self.assertEqual(reactivate_res.status_code, 302)
                del_url = reverse(
                    "books:catalog_delete",
                    kwargs={"group": group, "code": expected_code},
                )
                confirm_token = _extract_hidden_input(
                    self.client.get(del_url), "confirm_token"
                )
                delete_res = self.client.post(del_url, {"confirm_token": confirm_token})
                self.assertRedirects(
                    delete_res, reverse("books:catalog_list", kwargs={"group": group})
                )

    def test_admin_and_superuser_can_manage_publishers(self):
        for idx, user in enumerate((self.admin, self.superuser), start=3):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                expected_code = f"NXB0{idx}"
                res = self.client.post(
                    reverse("books:catalog_create", kwargs={"group": "nha-xuat-ban"}),
                    {"ten": f"NXB Mới {idx}", "mo_ta": ""},
                )
                self.assertRedirects(
                    res,
                    reverse(
                        "books:catalog_detail",
                        kwargs={"group": "nha-xuat-ban", "code": expected_code},
                    ),
                )
                self.assertTrue(NhaXuatBan.objects.filter(pk=expected_code).exists())

    def test_read_endpoints_reject_post_with_405_and_writes_enforce_csrf(self):
        self.client.force_login(self.admin)
        for url in (
            reverse("books:catalog_index"),
            reverse("books:catalog_list", kwargs={"group": "the-loai"}),
            reverse(
                "books:catalog_detail", kwargs={"group": "the-loai", "code": "TL01"}
            ),
        ):
            self.assertEqual(self.client.post(url).status_code, 405)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.admin)
        res = csrf_client.post(
            reverse("books:catalog_create", kwargs={"group": "the-loai"}),
            {"ten": "Thiếu CSRF", "mo_ta": ""},
        )
        self.assertEqual(res.status_code, 403)


class CatalogListSearchAndPaginationTests(TestCase):
    def setUp(self):
        self.admin = _make_user("list_admin", roles=(ADMIN,))
        self.client.force_login(self.admin)

    def test_empty_group_shows_empty_data_message(self):
        for spec in CATALOG_SPECS:
            with self.subTest(group=spec.slug):
                response = self.client.get(
                    reverse("books:catalog_list", kwargs={"group": spec.slug})
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, EMPTY_CATALOG_MESSAGE)
                self.assertNotContains(response, NO_MATCH_CATALOG_MESSAGE)

    def test_search_matches_code_and_name_without_diacritics_and_filters_status(self):
        long_desc = "A" * 120
        TheLoai.objects.create(
            ma_the_loai="TL03",
            ten_the_loai="Điều kỳ diệu",
            mo_ta=long_desc,
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )
        TheLoai.objects.create(ma_the_loai="TL01", ten_the_loai="Văn học", mo_ta="")
        TheLoai.objects.create(
            ma_the_loai="TL02", ten_the_loai="Khoa học viễn tưởng", mo_ta="Ngắn"
        )

        list_url = reverse("books:catalog_list", kwargs={"group": "the-loai"})
        full_res = self.client.get(list_url)
        codes = [row["code"] for row in full_res.context["rows"]]
        self.assertEqual(codes, ["TL01", "TL02", "TL03"])
        self.assertContains(full_res, f'title="{long_desc}"')

        # Diacritics- and case-insensitive match on Vietnamese name incl. đ/Đ.
        res_name = self.client.get(list_url, {"q": "dieu ky"})
        self.assertEqual([r["code"] for r in res_name.context["rows"]], ["TL03"])

        # Case-insensitive match on code.
        res_code = self.client.get(list_url, {"q": "tl02"})
        self.assertEqual([r["code"] for r in res_code.context["rows"]], ["TL02"])

        # Status filter.
        res_active = self.client.get(
            list_url, {"trang_thai": TrangThaiSuDung.DANG_SU_DUNG}
        )
        self.assertEqual(
            [r["code"] for r in res_active.context["rows"]], ["TL01", "TL02"]
        )

        res_inactive = self.client.get(
            list_url, {"trang_thai": TrangThaiSuDung.NGUNG_SU_DUNG}
        )
        self.assertEqual([r["code"] for r in res_inactive.context["rows"]], ["TL03"])
        self.assertContains(res_inactive, "Sử dụng lại")

        # No match message.
        res_none = self.client.get(list_url, {"q": "khong-co-ket-qua"})
        self.assertEqual(res_none.status_code, 200)
        self.assertContains(res_none, NO_MATCH_CATALOG_MESSAGE)

        # Combining diacritic only treated as no match.
        res_marks = self.client.get(list_url, {"q": "\u0301"})
        self.assertEqual(res_marks.status_code, 200)
        self.assertContains(res_marks, NO_MATCH_CATALOG_MESSAGE)

        # Invalid status shows validation error instead of 500.
        res_invalid_status = self.client.get(list_url, {"trang_thai": "INVALID"})
        self.assertEqual(res_invalid_status.status_code, 200)
        self.assertIn("trang_thai", res_invalid_status.context["form"].errors)

    def test_pagination_preserves_filters_and_handles_invalid_pages(self):
        TacGia.objects.bulk_create(
            [
                TacGia(
                    ma_tac_gia=f"TG{i:03d}",
                    ten_tac_gia=f"Nguyễn Tác Giả {i:02d}",
                    trang_thai_su_dung=TrangThaiSuDung.DANG_SU_DUNG,
                )
                for i in range(1, 26)
            ]
        )
        TacGia.objects.create(
            ma_tac_gia="TG099",
            ten_tac_gia="Nguyễn Đã Ngừng",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )

        list_url = reverse("books:catalog_list", kwargs={"group": "tac-gia"})
        base_params = {"q": "nguyen", "trang_thai": TrangThaiSuDung.DANG_SU_DUNG}

        page1 = self.client.get(list_url, base_params)
        self.assertEqual(len(page1.context["rows"]), 20)
        self.assertEqual(page1.context["result_count"], 25)
        self.assertEqual(page1.context["page_obj"].number, 1)
        next_qs = parse_qs(urlparse(page1.context["next_page_url"]).query)
        self.assertEqual(
            next_qs,
            {"q": ["nguyen"], "trang_thai": ["DANG_SU_DUNG"], "page": ["2"]},
        )

        page2 = self.client.get(list_url, {**base_params, "page": "2"})
        self.assertEqual(len(page2.context["rows"]), 5)
        self.assertEqual(
            [r["code"] for r in page2.context["rows"]],
            ["TG021", "TG022", "TG023", "TG024", "TG025"],
        )

        for raw_page, expected_page in (
            ("abc", 1),
            ("0", 1),
            ("-4", 1),
            ("999", 2),
        ):
            with self.subTest(raw_page=raw_page):
                res = self.client.get(list_url, {**base_params, "page": raw_page})
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.context["page_obj"].number, expected_page)

        # Back and cancel URLs preserve group, keyword, status, and page.
        expected_back = (
            f"{list_url}?q=nguyen&trang_thai=DANG_SU_DUNG&page=2"
        )
        query_suffix = "?q=nguyen&trang_thai=DANG_SU_DUNG&page=2"
        self.assertEqual(page2.context["create_url"].endswith(query_suffix), True)
        self.assertEqual(
            page2.context["rows"][0]["detail_url"].endswith(query_suffix), True
        )

        detail_res = self.client.get(
            reverse("books:catalog_detail", kwargs={"group": "tac-gia", "code": "TG021"})
            + query_suffix
        )
        self.assertEqual(detail_res.context["back_url"], expected_back)
        self.assertTrue(detail_res.context["edit_url"].endswith(query_suffix))

        for url_name, kwargs in (
            ("books:catalog_create", {"group": "tac-gia"}),
            ("books:catalog_update", {"group": "tac-gia", "code": "TG021"}),
            ("books:catalog_discontinue", {"group": "tac-gia", "code": "TG021"}),
            ("books:catalog_delete", {"group": "tac-gia", "code": "TG021"}),
        ):
            with self.subTest(url_name=url_name):
                res = self.client.get(reverse(url_name, kwargs=kwargs) + query_suffix)
                self.assertEqual(res.context["cancel_url"], expected_back)

        not_found_res = self.client.get(
            reverse(
                "books:catalog_detail", kwargs={"group": "tac-gia", "code": "TG404"}
            )
            + query_suffix
        )
        self.assertEqual(not_found_res.status_code, 404)
        self.assertEqual(not_found_res.context["back_url"], expected_back)


class CatalogCodeGenerationTests(TestCase):
    def test_empty_tables_use_prefix_and_min_width(self):
        self.assertEqual(generate_next_catalog_code(get_catalog_spec("the-loai")), "TL01")
        self.assertEqual(
            generate_next_catalog_code(get_catalog_spec("nha-xuat-ban")), "NXB01"
        )
        self.assertEqual(generate_next_catalog_code(get_catalog_spec("tac-gia")), "TG001")

    def test_sequence_and_width_follow_matching_codes_only(self):
        TheLoai.objects.bulk_create(
            [TheLoai(ma_the_loai=f"TL{i:02d}", ten_the_loai=f"TL {i}") for i in range(1, 18)]
        )
        TheLoai.objects.create(ma_the_loai="TL-999", ten_the_loai="Bỏ qua 1")
        TheLoai.objects.create(ma_the_loai="TL999X", ten_the_loai="Bỏ qua 2")
        TheLoai.objects.create(ma_the_loai="OTHER500", ten_the_loai="Bỏ qua 3")
        self.assertEqual(generate_next_catalog_code(get_catalog_spec("the-loai")), "TL18")

        # Wider zero-padded existing code expands padding width.
        TheLoai.objects.create(ma_the_loai="TL0005", ten_the_loai="Rộng 4")
        self.assertEqual(
            generate_next_catalog_code(get_catalog_spec("the-loai")), "TL0018"
        )

        # Overflow past min width grows naturally.
        NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB99", ten_nha_xuat_ban="NXB 99")
        self.assertEqual(
            generate_next_catalog_code(get_catalog_spec("nha-xuat-ban")), "NXB100"
        )

        TacGia.objects.create(ma_tac_gia="TG003", ten_tac_gia="TG 3")
        TacGia.objects.create(ma_tac_gia="TG201", ten_tac_gia="TG 201")
        self.assertEqual(
            generate_next_catalog_code(get_catalog_spec("tac-gia")), "TG202"
        )

    def test_create_retries_on_code_collision_integrity_error(self):
        spec = get_catalog_spec("the-loai")
        real_save = TheLoai.save
        calls = {"count": 0}

        def flaky_save(instance, *args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise IntegrityError("UNIQUE constraint failed: the_loai.ma_the_loai")
            return real_save(instance, *args, **kwargs)

        with (
            patch(
                "apps.books.catalog_services.generate_next_catalog_code",
                side_effect=["TL01", "TL02"],
            ),
            patch.object(TheLoai, "save", autospec=True, side_effect=flaky_save),
        ):
            created = create_catalog_item(spec, ten="Lịch sử", mo_ta="")

        self.assertEqual(created.ma_the_loai, "TL02")
        self.assertEqual(calls["count"], 2)


class CatalogCreateAndUpdateTests(TestCase):
    def setUp(self):
        self.admin = _make_user("crud_admin", roles=(ADMIN,))
        self.client.force_login(self.admin)

    def test_name_validation_rejects_blank_whitespace_and_over_255_chars(self):
        url = reverse("books:catalog_create", kwargs={"group": "the-loai"})
        for bad_name in ("", "   ", "\t\u00a0 "):
            with self.subTest(bad_name=repr(bad_name)):
                res = self.client.post(url, {"ten": bad_name, "mo_ta": ""})
                self.assertEqual(res.status_code, 200)
                self.assertIn("ten", res.context["form"].errors)
                self.assertEqual(TheLoai.objects.count(), 0)

        res_long = self.client.post(url, {"ten": "A" * 256, "mo_ta": ""})
        self.assertEqual(res_long.status_code, 200)
        self.assertContains(res_long, "không được vượt quá 255 ký tự")
        self.assertEqual(TheLoai.objects.count(), 0)

        res_exact = self.client.post(url, {"ten": f"  {'B' * 255}  ", "mo_ta": "  OK  "})
        self.assertEqual(res_exact.status_code, 302)
        created = TheLoai.objects.get(pk="TL01")
        self.assertEqual(created.ten_the_loai, "B" * 255)
        self.assertEqual(created.mo_ta, "OK")
        self.assertEqual(created.trang_thai_su_dung, TrangThaiSuDung.DANG_SU_DUNG)

    def test_duplicate_name_rules_for_category_publisher_and_author(self):
        for group, model, pk_field, name_field, err_msg in (
            ("the-loai", TheLoai, "ma_the_loai", "ten_the_loai", "Tên thể loại đã tồn tại."),
            (
                "nha-xuat-ban",
                NhaXuatBan,
                "ma_nha_xuat_ban",
                "ten_nha_xuat_ban",
                "Tên nhà xuất bản đã tồn tại.",
            ),
        ):
            with self.subTest(group=group):
                create_url = reverse("books:catalog_create", kwargs={"group": group})
                first = self.client.post(
                    create_url, {"ten": "  Văn học  ", "mo_ta": "Mô tả"}, follow=True
                )
                self.assertEqual(first.status_code, 200)
                self.assertContains(first, "thành công")

                # Strip + Python str.lower() catches non-ASCII case match.
                dup = self.client.post(create_url, {"ten": " VĂN HỌC ", "mo_ta": ""})
                self.assertEqual(dup.status_code, 200)
                self.assertContains(dup, err_msg)
                self.assertEqual(model.objects.count(), 1)

                # Different diacritics are allowed.
                no_diacritic = self.client.post(
                    create_url, {"ten": "Van hoc", "mo_ta": ""}
                )
                self.assertEqual(no_diacritic.status_code, 302)
                self.assertEqual(model.objects.count(), 2)

                # Simulated DB unique constraint race returns the same error without 500.
                spec = get_catalog_spec(group)
                with (
                    patch(
                        "apps.books.catalog_forms.is_catalog_name_duplicate",
                        return_value=False,
                    ),
                    patch(
                        "apps.books.catalog_services.is_catalog_name_duplicate",
                        return_value=False,
                    ),
                    patch.object(
                        model,
                        "save",
                        side_effect=IntegrityError(
                            f"UNIQUE constraint failed: index '{spec.unique_constraint_name}'"
                        ),
                    ),
                ):
                    race_res = self.client.post(create_url, {"ten": "Tranh chấp", "mo_ta": ""})
                self.assertEqual(race_res.status_code, 200)
                self.assertContains(race_res, err_msg)

        # Authors allow duplicates.
        author_url = reverse("books:catalog_create", kwargs={"group": "tac-gia"})
        self.assertEqual(
            self.client.post(author_url, {"ten": "Nguyễn Du", "mo_ta": "1"}).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(author_url, {"ten": "Nguyễn Du", "mo_ta": "2"}).status_code,
            302,
        )
        self.assertEqual(TacGia.objects.count(), 2)

    def test_update_ignores_code_and_status_excludes_self_allows_discontinued_and_keeps_links(self):
        cat = TheLoai.objects.create(
            ma_the_loai="TL01",
            ten_the_loai="Văn học",
            mo_ta="Cũ",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )
        other = TheLoai.objects.create(ma_the_loai="TL02", ten_the_loai="Khoa học")
        pub = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="Kim Đồng")
        book = _make_book("S000001", "9780306406157", publisher=pub, categories=[cat])

        edit_url = reverse(
            "books:catalog_update", kwargs={"group": "the-loai", "code": "TL01"}
        )
        edit_token = _extract_hidden_input(self.client.get(edit_url), "catalog_token")
        # Renaming to own lower-case variant succeeds; code/status POST tampering ignored.
        res = self.client.post(
            edit_url,
            {
                "ten": "  văn học  ",
                "mo_ta": "  Mới  ",
                "catalog_token": edit_token,
                "ma_the_loai": "TL99",
                "code": "TL99",
                "trang_thai_su_dung": TrangThaiSuDung.DANG_SU_DUNG,
            },
            follow=True,
        )
        self.assertRedirects(
            res,
            reverse("books:catalog_detail", kwargs={"group": "the-loai", "code": "TL01"}),
        )
        self.assertContains(res, "Cập nhật thể loại thành công")
        cat.refresh_from_db()
        self.assertEqual(cat.ten_the_loai, "văn học")
        self.assertEqual(cat.mo_ta, "Mới")
        self.assertEqual(cat.trang_thai_su_dung, TrangThaiSuDung.NGUNG_SU_DUNG)
        self.assertFalse(TheLoai.objects.filter(pk="TL99").exists())
        self.assertEqual(list(book.the_loai.values_list("pk", flat=True)), ["TL01"])

        # Colliding with another record fails.
        dup_res = self.client.post(
            edit_url,
            {"ten": f" {other.ten_the_loai.upper()} ", "catalog_token": edit_token},
        )
        self.assertEqual(dup_res.status_code, 200)
        self.assertContains(dup_res, "Tên thể loại đã tồn tại.")

        # Update unique constraint IntegrityError race handled cleanly.
        with (
            patch(
                "apps.books.catalog_forms.is_catalog_name_duplicate",
                return_value=False,
            ),
            patch(
                "apps.books.catalog_services.is_catalog_name_duplicate",
                return_value=False,
            ),
            patch.object(
                TheLoai,
                "save",
                side_effect=IntegrityError(
                    "UNIQUE constraint failed: index 'unique_ten_the_loai'"
                ),
            ),
        ):
            race_res = self.client.post(
                edit_url,
                {"ten": "Khoa học", "mo_ta": "", "catalog_token": edit_token},
            )
        self.assertEqual(race_res.status_code, 200)
        self.assertContains(race_res, "Tên thể loại đã tồn tại.")


class CatalogStatusTransitionAndCn07Tests(TestCase):
    def setUp(self):
        self.admin = _make_user(
            "status_admin", roles=(ADMIN,), first_name="An", last_name="Quản trị"
        )
        self.client.force_login(self.admin)
        self.cat = TheLoai.objects.create(ma_the_loai="TL01", ten_the_loai="Thiếu nhi")
        self.author = TacGia.objects.create(ma_tac_gia="TG001", ten_tac_gia="Tô Hoài")
        self.pub = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="Kim Đồng"
        )
        self.book = _make_book(
            "S000001",
            "9780306406157",
            publisher=self.pub,
            authors=[self.author],
            categories=[self.cat],
            status=TrangThaiKinhDoanh.DANG_KINH_DOANH,
        )

    def test_discontinue_and_reactivate_lifecycle_logs_and_double_submit_guard(self):
        cases = (
            ("the-loai", TheLoai, "TL01", "TheLoai", "Thể loại", "thể loại"),
            ("tac-gia", TacGia, "TG001", "TacGia", "Tác giả", "tác giả"),
            (
                "nha-xuat-ban",
                NhaXuatBan,
                "NXB01",
                "NhaXuatBan",
                "Nhà xuất bản",
                "nhà xuất bản",
            ),
        )
        for group, model, code, audit_obj, label, label_lower in cases:
            with self.subTest(group=group):
                detail_url = reverse(
                    "books:catalog_detail", kwargs={"group": group, "code": code}
                )
                disc_url = reverse(
                    "books:catalog_discontinue", kwargs={"group": group, "code": code}
                )
                react_url = reverse(
                    "books:catalog_reactivate", kwargs={"group": group, "code": code}
                )

                # Re-activating while already active is refused on GET and POST with no log.
                spec = get_catalog_spec(group)
                same_row_token = compute_catalog_identity_token(spec, code)
                for method in ("get", "post"):
                    res = getattr(self.client, method)(
                        react_url,
                        {"ly_do": "Không hợp lệ", "catalog_token": same_row_token},
                        follow=True,
                    )
                    self.assertRedirects(res, detail_url)
                    self.assertContains(res, f"{label} đang được sử dụng")
                self.assertEqual(
                    NhatKyThaoTac.objects.filter(
                        loai_doi_tuong=audit_obj, ma_doi_tuong=code
                    ).count(),
                    0,
                )

                # GET discontinue does not modify status.
                get_disc = self.client.get(disc_url)
                self.assertEqual(get_disc.status_code, 200)
                disc_token = _extract_hidden_input(get_disc, "catalog_token")
                self.assertEqual(
                    model.objects.get(pk=code).trang_thai_su_dung,
                    TrangThaiSuDung.DANG_SU_DUNG,
                )

                # Blank, whitespace, and > 255-char reason fail validation.
                for bad_reason in ("", "   ", "R" * 256):
                    bad_res = self.client.post(
                        disc_url, {"ly_do": bad_reason, "catalog_token": disc_token}
                    )
                    self.assertEqual(bad_res.status_code, 200)
                    self.assertIn("ly_do", bad_res.context["form"].errors)

                # Valid discontinue updates status, keeps book active & linked, writes log.
                disc_res = self.client.post(
                    disc_url,
                    {"ly_do": "  Tạm ngưng sử dụng  ", "catalog_token": disc_token},
                    follow=True,
                )
                self.assertRedirects(disc_res, detail_url)
                self.assertContains(disc_res, f"Ngừng sử dụng {label_lower} thành công")
                self.assertContains(disc_res, "Tạm ngưng sử dụng")
                self.assertContains(disc_res, "status_admin")
                self.assertContains(disc_res, "An Quản trị")
                self.assertEqual(disc_res.context["linked_book_count"], 1)

                self.assertEqual(
                    model.objects.get(pk=code).trang_thai_su_dung,
                    TrangThaiSuDung.NGUNG_SU_DUNG,
                )
                self.book.refresh_from_db()
                self.assertEqual(
                    self.book.trang_thai_kinh_doanh, TrangThaiKinhDoanh.DANG_KINH_DOANH
                )

                disc_log = NhatKyThaoTac.objects.get(
                    loai_doi_tuong=audit_obj,
                    ma_doi_tuong=code,
                    hanh_dong=AUDIT_ACTION_DISCONTINUE,
                )
                self.assertEqual(disc_log.ly_do, "Tạm ngưng sử dụng")
                self.assertEqual(disc_log.tai_khoan_id, self.admin.pk)
                self.assertEqual(
                    json.loads(disc_log.du_lieu_truoc),
                    {"trang_thai_su_dung": TrangThaiSuDung.DANG_SU_DUNG},
                )
                self.assertEqual(
                    json.loads(disc_log.du_lieu_sau),
                    {"trang_thai_su_dung": TrangThaiSuDung.NGUNG_SU_DUNG},
                )

                # Double submit & GET while already discontinued produce no second log.
                for method in ("get", "post"):
                    again = getattr(self.client, method)(
                        disc_url,
                        {"ly_do": "Gửi lần 2", "catalog_token": disc_token},
                        follow=True,
                    )
                    self.assertRedirects(again, detail_url)
                    self.assertContains(again, f"{label} đã ngừng sử dụng")
                self.assertEqual(
                    NhatKyThaoTac.objects.filter(
                        loai_doi_tuong=audit_obj,
                        ma_doi_tuong=code,
                        hanh_dong=AUDIT_ACTION_DISCONTINUE,
                    ).count(),
                    1,
                )

                # Re-activate requires a valid reason.
                react_token = _extract_hidden_input(
                    self.client.get(react_url), "catalog_token"
                )
                bad_react = self.client.post(
                    react_url, {"ly_do": "   ", "catalog_token": react_token}
                )
                self.assertEqual(bad_react.status_code, 200)
                self.assertIn("ly_do", bad_react.context["form"].errors)

                # Valid re-activate restores DANG_SU_DUNG and logs SU_DUNG_LAI.
                react_res = self.client.post(
                    react_url,
                    {"ly_do": "  Mở lại danh mục  ", "catalog_token": react_token},
                    follow=True,
                )
                self.assertRedirects(react_res, detail_url)
                self.assertContains(react_res, f"Sử dụng lại {label_lower} thành công")
                self.assertContains(react_res, "Mở lại danh mục")
                self.assertEqual(
                    react_res.context["latest_status_log"]["action"],
                    AUDIT_ACTION_REACTIVATE,
                )
                self.assertEqual(
                    model.objects.get(pk=code).trang_thai_su_dung,
                    TrangThaiSuDung.DANG_SU_DUNG,
                )

                react_log = NhatKyThaoTac.objects.get(
                    loai_doi_tuong=audit_obj,
                    ma_doi_tuong=code,
                    hanh_dong=AUDIT_ACTION_REACTIVATE,
                )
                self.assertEqual(react_log.ly_do, "Mở lại danh mục")
                self.assertEqual(
                    json.loads(react_log.du_lieu_truoc),
                    {"trang_thai_su_dung": TrangThaiSuDung.NGUNG_SU_DUNG},
                )
                self.assertEqual(
                    json.loads(react_log.du_lieu_sau),
                    {"trang_thai_su_dung": TrangThaiSuDung.DANG_SU_DUNG},
                )

        # Book links stay untouched after the full discontinue/reactivate cycle.
        self.assertEqual(list(self.book.the_loai.values_list("pk", flat=True)), ["TL01"])
        self.assertEqual(list(self.book.tac_gia.values_list("pk", flat=True)), ["TG001"])
        self.assertEqual(self.book.nha_xuat_ban_id, "NXB01")

    def test_concurrent_discontinue_conditional_update_zero_does_not_log(self):
        disc_url = reverse(
            "books:catalog_discontinue", kwargs={"group": "the-loai", "code": "TL01"}
        )
        detail_url = reverse(
            "books:catalog_detail", kwargs={"group": "the-loai", "code": "TL01"}
        )
        disc_token = _extract_hidden_input(self.client.get(disc_url), "catalog_token")
        with patch("django.db.models.query.QuerySet.update", return_value=0):
            res = self.client.post(
                disc_url, {"ly_do": "Đua lệnh", "catalog_token": disc_token}, follow=True
            )

        self.assertRedirects(res, detail_url)
        self.assertContains(res, "Thể loại đã ngừng sử dụng")
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_discontinued_item_rejected_by_cn07_book_form_and_accepted_after_reactivate(self):
        payload = {
            "ten_sach": "Sách mới",
            "isbn": "9780134685991",
            "nam_xuat_ban": "2024",
            "gia_ban_hien_hanh": "90000",
            "tac_gia": ["TG001"],
            "the_loai": ["TL01"],
            "nha_xuat_ban": "NXB01",
            "mo_ta": "",
        }
        for group, code, field_name in (
            ("the-loai", "TL01", "the_loai"),
            ("tac-gia", "TG001", "tac_gia"),
            ("nha-xuat-ban", "NXB01", "nha_xuat_ban"),
        ):
            with self.subTest(group=group):
                disc_url = reverse(
                    "books:catalog_discontinue",
                    kwargs={"group": group, "code": code},
                )
                disc_token = _extract_hidden_input(
                    self.client.get(disc_url), "catalog_token"
                )
                self.client.post(
                    disc_url, {"ly_do": "Tạm khóa", "catalog_token": disc_token}
                )
                form_inactive = BookForm(data=payload)
                self.assertFalse(form_inactive.is_valid())
                self.assertIn(field_name, form_inactive.errors)

                react_url = reverse(
                    "books:catalog_reactivate",
                    kwargs={"group": group, "code": code},
                )
                react_token = _extract_hidden_input(
                    self.client.get(react_url), "catalog_token"
                )
                self.client.post(
                    react_url, {"ly_do": "Mở khóa", "catalog_token": react_token}
                )
                form_active = BookForm(data=payload)
                self.assertTrue(form_active.is_valid(), form_active.errors)


class CatalogDeleteNotFoundAndErrorTests(TestCase):
    def setUp(self):
        self.admin = _make_user("del_admin", roles=(ADMIN,))
        self.client.force_login(self.admin)

    def test_delete_blocked_when_referenced_by_books(self):
        cat = TheLoai.objects.create(ma_the_loai="TL01", ten_the_loai="Kinh tế")
        author = TacGia.objects.create(ma_tac_gia="TG001", ten_tac_gia="Adam Smith")
        pub = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="Lao Động")
        _make_book(
            "S000001",
            "9780306406157",
            publisher=pub,
            authors=[author],
            categories=[cat],
        )
        _make_book(
            "S000002",
            "9780134685991",
            publisher=pub,
            authors=[author],
            categories=[cat],
        )

        for group, model, code, label_lower in (
            ("the-loai", TheLoai, "TL01", "thể loại"),
            ("tac-gia", TacGia, "TG001", "tác giả"),
            ("nha-xuat-ban", NhaXuatBan, "NXB01", "nhà xuất bản"),
        ):
            with self.subTest(group=group):
                delete_url = reverse(
                    "books:catalog_delete", kwargs={"group": group, "code": code}
                )
                expected_msg = (
                    f"Không thể xóa: {label_lower} đang được sử dụng (2 sách liên kết)."
                )
                get_res = self.client.get(delete_url)
                self.assertEqual(get_res.status_code, 200)
                self.assertTrue(get_res.context["is_blocked"])
                self.assertContains(get_res, expected_msg)
                confirm_token = _extract_hidden_input(get_res, "confirm_token")

                post_res = self.client.post(delete_url, {"confirm_token": confirm_token})
                self.assertEqual(post_res.status_code, 200)
                self.assertContains(post_res, expected_msg)
                obj = model.objects.get(pk=code)
                self.assertEqual(obj.trang_thai_su_dung, TrangThaiSuDung.DANG_SU_DUNG)

        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_delete_blockers_inspects_future_related_objects_generically(self):
        cat = TheLoai.objects.create(ma_the_loai="TL01", ten_the_loai="Mới")
        fake_manager = MagicMock()
        fake_manager.filter.return_value.count.return_value = 3
        class _FakePromoCategory:
            _base_manager = fake_manager
            _meta = SimpleNamespace(
                verbose_name_plural="khuyến mãi thể loại", db_table="khuyen_mai_tl"
            )

        fake_rel = SimpleNamespace(
            many_to_many=False,
            related_model=_FakePromoCategory,
            field=SimpleNamespace(name="the_loai"),
        )
        spec = get_catalog_spec("the-loai")
        with patch.object(
            TheLoai._meta,
            "related_objects",
            (*TheLoai._meta.related_objects, fake_rel),
        ):
            blockers = get_catalog_delete_blockers(spec, cat)

        self.assertTrue(blockers.is_blocked)
        self.assertEqual(blockers.book_count, 0)
        self.assertEqual(blockers.other_blockers, ("3 khuyến mãi thể loại",))
        self.assertIn("3 khuyến mãi thể loại", blockers.format_message(spec))

    def test_delete_handles_protected_error_and_integrity_error_race(self):
        TheLoai.objects.create(ma_the_loai="TL01", ten_the_loai="Đang xóa")
        delete_url = reverse(
            "books:catalog_delete", kwargs={"group": "the-loai", "code": "TL01"}
        )
        confirm_token = _extract_hidden_input(
            self.client.get(delete_url), "confirm_token"
        )
        for exc in (
            ProtectedError("protected", set()),
            IntegrityError("foreign key constraint failed"),
        ):
            with self.subTest(exc=type(exc).__name__):
                with patch.object(TheLoai, "delete", side_effect=exc):
                    res = self.client.post(delete_url, {"confirm_token": confirm_token})
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "Không thể xóa: thể loại đang được sử dụng")
                self.assertTrue(TheLoai.objects.filter(pk="TL01").exists())
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_delete_unreferenced_active_and_discontinued_logs_snapshot_and_updates_cn07(self):
        TheLoai.objects.create(
            ma_the_loai="TL01",
            ten_the_loai="Xóa được",
            mo_ta="Chi tiết",
            trang_thai_su_dung=TrangThaiSuDung.NGUNG_SU_DUNG,
        )
        TacGia.objects.create(ma_tac_gia="TG001", ten_tac_gia="Tác giả tự do")
        NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="NXB tự do")

        for group, model, code, audit_obj, pk_field, name_field, label_lower in (
            ("the-loai", TheLoai, "TL01", "TheLoai", "ma_the_loai", "ten_the_loai", "thể loại"),
            ("tac-gia", TacGia, "TG001", "TacGia", "ma_tac_gia", "ten_tac_gia", "tác giả"),
            (
                "nha-xuat-ban",
                NhaXuatBan,
                "NXB01",
                "NhaXuatBan",
                "ma_nha_xuat_ban",
                "ten_nha_xuat_ban",
                "nhà xuất bản",
            ),
        ):
            with self.subTest(group=group):
                del_url = reverse(
                    "books:catalog_delete", kwargs={"group": group, "code": code}
                )
                confirm_token = _extract_hidden_input(
                    self.client.get(del_url), "confirm_token"
                )
                res = self.client.post(
                    del_url, {"confirm_token": confirm_token}, follow=True
                )
                self.assertRedirects(
                    res, reverse("books:catalog_list", kwargs={"group": group})
                )
                self.assertContains(res, f"Xóa {label_lower} thành công")
                self.assertFalse(model.objects.filter(pk=code).exists())

                log = NhatKyThaoTac.objects.get(
                    loai_doi_tuong=audit_obj,
                    ma_doi_tuong=code,
                    hanh_dong=AUDIT_ACTION_DELETE,
                )
                snapshot = json.loads(log.du_lieu_truoc)
                self.assertEqual(snapshot[pk_field], code)
                self.assertIn(name_field, snapshot)
                self.assertIn("mo_ta", snapshot)
                self.assertIn("trang_thai_su_dung", snapshot)
                self.assertIsNone(log.du_lieu_sau)
                self.assertEqual(log.tai_khoan_id, self.admin.pk)

        # Deleted records disappear from CN07 BookForm choices.
        book_form = BookForm()
        self.assertEqual(list(book_form.fields["the_loai"].queryset), [])
        self.assertEqual(list(book_form.fields["tac_gia"].queryset), [])
        self.assertEqual(list(book_form.fields["nha_xuat_ban"].queryset), [])

    def test_not_found_pages_return_404_with_message_and_back_link(self):
        for url_name in (
            "books:catalog_detail",
            "books:catalog_update",
            "books:catalog_discontinue",
            "books:catalog_reactivate",
            "books:catalog_delete",
        ):
            with self.subTest(url_name=url_name):
                res = self.client.get(
                    reverse(url_name, kwargs={"group": "the-loai", "code": "TL999"})
                )
                self.assertEqual(res.status_code, 404)
                self.assertContains(res, CATALOG_NOT_FOUND_MESSAGE, status_code=404)
                self.assertContains(
                    res,
                    reverse("books:catalog_list", kwargs={"group": "the-loai"}),
                    status_code=404,
                )

    def test_database_errors_render_friendly_messages_without_500(self):
        TheLoai.objects.create(ma_the_loai="TL01", ten_the_loai="Văn học")
        list_url = reverse("books:catalog_list", kwargs={"group": "the-loai"})
        detail_url = reverse(
            "books:catalog_detail", kwargs={"group": "the-loai", "code": "TL01"}
        )

        with patch(
            "apps.books.catalog_views.query_catalog_items",
            side_effect=DatabaseError("db down"),
        ):
            list_res = self.client.get(list_url)
        self.assertEqual(list_res.status_code, 200)
        self.assertContains(list_res, CATALOG_LOAD_ERROR_MESSAGE)

        with patch(
            "apps.books.catalog_views.get_catalog_item",
            side_effect=DatabaseError("db down"),
        ):
            detail_res = self.client.get(detail_url)
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, CATALOG_LOAD_ERROR_MESSAGE)

        with patch(
            "apps.books.catalog_views.create_catalog_item",
            side_effect=DatabaseError("write failed"),
        ):
            create_res = self.client.post(
                reverse("books:catalog_create", kwargs={"group": "the-loai"}),
                {"ten": "Khoa học", "mo_ta": ""},
            )
        self.assertEqual(create_res.status_code, 200)
        self.assertContains(create_res, SAVE_ERROR_MESSAGE)
        self.assertNotContains(create_res, "Thêm thể loại thành công")

        spec = get_catalog_spec("the-loai")
        item = TheLoai.objects.get(pk="TL01")
        identity_token = compute_catalog_identity_token(spec, "TL01")
        delete_token = compute_catalog_delete_token(spec, item)

        with patch(
            "apps.books.catalog_views.update_catalog_item",
            side_effect=DatabaseError("write failed"),
        ):
            update_res = self.client.post(
                reverse(
                    "books:catalog_update", kwargs={"group": "the-loai", "code": "TL01"}
                ),
                {"ten": "Văn học mới", "mo_ta": "", "catalog_token": identity_token},
            )
        self.assertEqual(update_res.status_code, 200)
        self.assertContains(update_res, SAVE_ERROR_MESSAGE)

        with patch(
            "apps.books.catalog_views.discontinue_catalog_item",
            side_effect=DatabaseError("write failed"),
        ):
            disc_res = self.client.post(
                reverse(
                    "books:catalog_discontinue",
                    kwargs={"group": "the-loai", "code": "TL01"},
                ),
                {"ly_do": "Lỗi DB", "catalog_token": identity_token},
            )
        self.assertEqual(disc_res.status_code, 200)
        self.assertContains(disc_res, SAVE_ERROR_MESSAGE)

        with patch(
            "apps.books.catalog_views.delete_catalog_item",
            side_effect=DatabaseError("write failed"),
        ):
            del_res = self.client.post(
                reverse(
                    "books:catalog_delete", kwargs={"group": "the-loai", "code": "TL01"}
                ),
                {"confirm_token": delete_token},
            )
        self.assertEqual(del_res.status_code, 200)
        self.assertContains(del_res, SAVE_ERROR_MESSAGE)


class CatalogCodeReuseStalenessAndHistoryTests(TestCase):
    """Regression tests for review findings F1 (stale form tokens) and F2 (status log cutoff)."""

    def setUp(self):
        self.admin = _make_user(
            "reuse_admin", roles=(ADMIN,), first_name="Minh", last_name="Admin"
        )
        self.client.force_login(self.admin)

    def _create_via_view(self, group: str, name: str, description: str = "") -> str:
        res = self.client.post(
            reverse("books:catalog_create", kwargs={"group": group}),
            {"ten": name, "mo_ta": description},
        )
        self.assertEqual(res.status_code, 302)
        return res["Location"].rstrip("/").split("/")[-1]

    def _delete_via_view(self, group: str, code: str) -> None:
        del_url = reverse("books:catalog_delete", kwargs={"group": group, "code": code})
        token = _extract_hidden_input(self.client.get(del_url), "confirm_token")
        res = self.client.post(del_url, {"confirm_token": token})
        self.assertEqual(res.status_code, 302)

    def _discontinue_via_view(self, group: str, code: str, reason: str) -> None:
        disc_url = reverse(
            "books:catalog_discontinue", kwargs={"group": group, "code": code}
        )
        token = _extract_hidden_input(self.client.get(disc_url), "catalog_token")
        res = self.client.post(disc_url, {"ly_do": reason, "catalog_token": token})
        self.assertEqual(res.status_code, 302)

    def test_stale_forms_rejected_when_code_is_reused_after_audited_delete(self):
        for group in ("the-loai", "tac-gia"):
            spec = get_catalog_spec(group)

            # 1. Delete confirmation opened on old record cannot delete new record reusing code.
            with self.subTest(group=group, action="delete"):
                code = self._create_via_view(group, f"Gốc xóa {group}", "Mô tả cũ")
                del_url = reverse(
                    "books:catalog_delete", kwargs={"group": group, "code": code}
                )
                stale_token = _extract_hidden_input(
                    self.client.get(del_url), "confirm_token"
                )
                self._delete_via_view(group, code)
                reused_code = self._create_via_view(group, f"Mới xóa {group}", "Mô tả mới")
                self.assertEqual(reused_code, code)

                log_count_before = NhatKyThaoTac.objects.count()
                res = self.client.post(del_url, {"confirm_token": stale_token})
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, spec.delete_stale_message)
                current = spec.model.objects.get(pk=code)
                self.assertEqual(getattr(current, spec.name_field), f"Mới xóa {group}")
                self.assertEqual(current.mo_ta, "Mô tả mới")
                self.assertEqual(NhatKyThaoTac.objects.count(), log_count_before)

                # Cleanup so each subtest reuses the highest code independently.
                self._delete_via_view(group, code)

            # 2. Update form opened on old record cannot overwrite new record reusing code.
            with self.subTest(group=group, action="update"):
                code = self._create_via_view(group, f"Gốc sửa {group}", "Mô tả cũ")
                edit_url = reverse(
                    "books:catalog_update", kwargs={"group": group, "code": code}
                )
                stale_token = _extract_hidden_input(
                    self.client.get(edit_url), "catalog_token"
                )
                self._delete_via_view(group, code)
                reused_code = self._create_via_view(group, f"Mới sửa {group}", "Giữ nguyên")
                self.assertEqual(reused_code, code)

                log_count_before = NhatKyThaoTac.objects.count()
                res = self.client.post(
                    edit_url,
                    {
                        "ten": "Ghi đè nhầm",
                        "mo_ta": "Bị ghi đè",
                        "catalog_token": stale_token,
                    },
                )
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, spec.stale_message)
                current = spec.model.objects.get(pk=code)
                self.assertEqual(getattr(current, spec.name_field), f"Mới sửa {group}")
                self.assertEqual(current.mo_ta, "Giữ nguyên")
                self.assertEqual(NhatKyThaoTac.objects.count(), log_count_before)
                self._delete_via_view(group, code)

            # 3. Discontinue form opened on old record cannot discontinue new record reusing code.
            with self.subTest(group=group, action="discontinue"):
                code = self._create_via_view(group, f"Gốc ngừng {group}")
                disc_url = reverse(
                    "books:catalog_discontinue", kwargs={"group": group, "code": code}
                )
                stale_token = _extract_hidden_input(
                    self.client.get(disc_url), "catalog_token"
                )
                self._delete_via_view(group, code)
                reused_code = self._create_via_view(group, f"Mới ngừng {group}")
                self.assertEqual(reused_code, code)

                log_count_before = NhatKyThaoTac.objects.count()
                res = self.client.post(
                    disc_url,
                    {"ly_do": "Ngừng nhầm bản ghi mới", "catalog_token": stale_token},
                )
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, spec.stale_message)
                current = spec.model.objects.get(pk=code)
                self.assertEqual(
                    current.trang_thai_su_dung, TrangThaiSuDung.DANG_SU_DUNG
                )
                self.assertEqual(NhatKyThaoTac.objects.count(), log_count_before)
                self._delete_via_view(group, code)

            # 4. Re-activate form opened on old discontinued record cannot act on new record
            #    reusing code (both when replacement is discontinued and when it is active).
            for replacement_discontinued in (True, False):
                with self.subTest(
                    group=group,
                    action="reactivate",
                    replacement_discontinued=replacement_discontinued,
                ):
                    code = self._create_via_view(group, f"Gốc mở lại {group}")
                    self._discontinue_via_view(group, code, "Ngừng bản cũ")
                    react_url = reverse(
                        "books:catalog_reactivate",
                        kwargs={"group": group, "code": code},
                    )
                    stale_token = _extract_hidden_input(
                        self.client.get(react_url), "catalog_token"
                    )
                    self._delete_via_view(group, code)
                    reused_code = self._create_via_view(group, f"Mới mở lại {group}")
                    self.assertEqual(reused_code, code)
                    expected_status = TrangThaiSuDung.DANG_SU_DUNG
                    if replacement_discontinued:
                        self._discontinue_via_view(group, code, "Ngừng bản mới")
                        expected_status = TrangThaiSuDung.NGUNG_SU_DUNG

                    log_count_before = NhatKyThaoTac.objects.count()
                    res = self.client.post(
                        react_url,
                        {"ly_do": "Mở lại nhầm", "catalog_token": stale_token},
                    )
                    self.assertEqual(res.status_code, 200)
                    self.assertContains(res, spec.stale_message)
                    current = spec.model.objects.get(pk=code)
                    self.assertEqual(current.trang_thai_su_dung, expected_status)
                    self.assertEqual(NhatKyThaoTac.objects.count(), log_count_before)
                    self._delete_via_view(group, code)

    def test_stale_forms_rejected_after_untracked_orm_delete_and_in_place_edit_before_delete(self):
        spec = get_catalog_spec("the-loai")
        code = self._create_via_view("the-loai", "Bản gốc ORM", "Cũ")
        edit_url = reverse(
            "books:catalog_update", kwargs={"group": "the-loai", "code": code}
        )
        del_url = reverse(
            "books:catalog_delete", kwargs={"group": "the-loai", "code": code}
        )
        stale_edit_token = _extract_hidden_input(
            self.client.get(edit_url), "catalog_token"
        )
        stale_del_token = _extract_hidden_input(
            self.client.get(del_url), "confirm_token"
        )

        TheLoai.objects.filter(pk=code).delete()
        TheLoai.objects.create(
            ma_the_loai=code, ten_the_loai="Bản thay thế ORM", mo_ta="Mới"
        )

        edit_res = self.client.post(
            edit_url,
            {"ten": "Ghi đè", "mo_ta": "", "catalog_token": stale_edit_token},
        )
        self.assertEqual(edit_res.status_code, 200)
        self.assertContains(edit_res, spec.stale_message)
        self.assertEqual(TheLoai.objects.get(pk=code).ten_the_loai, "Bản thay thế ORM")

        del_res = self.client.post(del_url, {"confirm_token": stale_del_token})
        self.assertEqual(del_res.status_code, 200)
        self.assertContains(del_res, spec.delete_stale_message)
        self.assertTrue(TheLoai.objects.filter(pk=code).exists())

        # Editing the same row rotates delete confirm_token so user re-confirms updated data.
        fresh_del_token = _extract_hidden_input(del_res, "confirm_token")
        fresh_edit_token = _extract_hidden_input(edit_res, "catalog_token")
        self.client.post(
            edit_url,
            {"ten": "Đã đổi tên", "mo_ta": "Khác", "catalog_token": fresh_edit_token},
        )
        del_after_edit = self.client.post(del_url, {"confirm_token": fresh_del_token})
        self.assertEqual(del_after_edit.status_code, 200)
        self.assertContains(del_after_edit, spec.delete_stale_message)
        self.assertTrue(TheLoai.objects.filter(pk=code).exists())
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_detail_page_hides_status_history_from_previous_deleted_record(self):
        for group in ("the-loai", "tac-gia"):
            with self.subTest(group=group):
                code = self._create_via_view(group, f"Cũ {group}")
                self._discontinue_via_view(group, code, "Lý do của bản ghi cũ")

                detail_url = reverse(
                    "books:catalog_detail", kwargs={"group": group, "code": code}
                )
                before_delete = self.client.get(detail_url)
                self.assertContains(before_delete, "Lý do của bản ghi cũ")

                self._delete_via_view(group, code)
                reused_code = self._create_via_view(group, f"Mới {group}")
                self.assertEqual(reused_code, code)

                after_recreate = self.client.get(detail_url)
                self.assertEqual(after_recreate.status_code, 200)
                self.assertIsNone(after_recreate.context["latest_status_log"])
                self.assertNotContains(after_recreate, "Lý do của bản ghi cũ")
                self.assertNotContains(after_recreate, "Thay đổi trạng thái gần nhất")

                # Subsequent status change on the new record appears normally.
                self._discontinue_via_view(group, code, "Lý do của bản ghi mới")
                after_new_disc = self.client.get(detail_url)
                self.assertContains(after_new_disc, "Lý do của bản ghi mới")
                self.assertNotContains(after_new_disc, "Lý do của bản ghi cũ")

    def test_detail_page_hides_previous_history_under_identical_timestamp_and_orm_delete(self):
        frozen = datetime(2026, 12, 11, 10, 0, 0, tzinfo=dt_timezone.utc)
        with patch("apps.books.catalog_services.timezone") as catalog_clock:
            catalog_clock.now.return_value = frozen
            code = self._create_via_view("the-loai", "Cùng thời điểm cũ")
            self._discontinue_via_view("the-loai", code, "Lý do cùng timestamp cũ")
            self._delete_via_view("the-loai", code)
            reused = self._create_via_view("the-loai", "Cùng thời điểm mới")
            self.assertEqual(reused, code)

            detail_url = reverse(
                "books:catalog_detail", kwargs={"group": "the-loai", "code": code}
            )
            res = self.client.get(detail_url)
            self.assertIsNone(res.context["latest_status_log"])
            self.assertNotContains(res, "Lý do cùng timestamp cũ")

            self._discontinue_via_view("the-loai", code, "Lý do cùng timestamp mới")
            res_new = self.client.get(detail_url)
            self.assertContains(res_new, "Lý do cùng timestamp mới")

        # Raw ORM delete also hides the old record's status log on code reuse.
        TheLoai.objects.filter(pk=code).delete()
        TheLoai.objects.create(ma_the_loai=code, ten_the_loai="Sau ORM delete")
        res_orm = self.client.get(detail_url)
        self.assertIsNone(res_orm.context["latest_status_log"])
        self.assertNotContains(res_orm, "Lý do cùng timestamp mới")

    def test_catalog_status_confirm_failed_submit_has_at_most_one_alert_region(self):
        code = self._create_via_view("the-loai", "Thể loại kiểm thử lỗi")
        disc_url = reverse(
            "books:catalog_discontinue", kwargs={"group": "the-loai", "code": code}
        )
        token = self.client.get(disc_url).context["form"]["catalog_token"].value()
        res = self.client.post(disc_url, {"catalog_token": token, "ly_do": ""})
        self.assertEqual(res.status_code, 200)
        html = res.content.decode("utf-8")
        self.assertIn("Vui lòng kiểm tra 1 mục bên dưới", html)
        self.assertIn('href="#id_ly_do"', html)
        self.assertIn('role="group"', html)
        self.assertIn("data-error-summary-autofocus", html)
        self.assertLessEqual(html.count('role="alert"'), 1)

    def test_catalog_ui_redesign_badges_primary_cell_filters_and_buttons(self):
        solid_danger_re = re.compile(r'class="[^"]*\bbtn--danger\b(?!-outline)')

        active_code = self._create_via_view("the-loai", "Văn học kinh điển")
        stopped_code = self._create_via_view("the-loai", "Sách ngừng lưu hành")
        self._discontinue_via_view("the-loai", stopped_code, "Ngừng sử dụng kiểm thử UI")
        # Also create one publisher to test view-only Inventory Staff on nha-xuat-ban tab.
        pub_code = self._create_via_view("nha-xuat-ban", "NXB Kim Đồng UI")

        list_url = reverse("books:catalog_list", kwargs={"group": "the-loai"})
        res = self.client.get(list_url)
        html = res.content.decode("utf-8")

        self.assertIn("list-filter-bar", html)
        self.assertIn("list-results-card", html)
        self.assertIn("list-table--cards", html)
        self.assertIn("list-table__action-group", html)
        self.assertIn('role="table"', html)
        self.assertIn('role="columnheader"', html)
        self.assertIn('role="cell"', html)
        self.assertIn('data-label="Mô tả"', html)
        self.assertIn('<span class="badge badge--dot badge--success">Đang sử dụng</span>', html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng sử dụng</span>', html)
        self.assertNotIn("badge--danger", html)
        self.assertIn("btn--danger-outline", html)
        self.assertIsNone(solid_danger_re.search(html))
        self.assertNotIn("Xóa điều kiện", html)
        self.assertNotIn("Xóa bộ lọc", html)

        # Primary cell combines name link + code muted below.
        detail_url = reverse("books:catalog_detail", kwargs={"group": "the-loai", "code": active_code})
        self.assertRegex(
            html,
            rf'<td[^>]*list-table__primary[^>]*>[\s\S]*?<a href="{re.escape(detail_url)}"[^>]*>Văn học kinh điển</a>[\s\S]*?{active_code}',
        )

        # Clear button hidden on empty submit, visible on active or invalid filter.
        self.assertNotContains(self.client.get(list_url, {"q": "   ", "trang_thai": ""}), "Xóa bộ lọc")
        self.assertContains(self.client.get(list_url, {"q": "Văn học"}), "Xóa bộ lọc")
        self.assertContains(self.client.get(list_url, {"trang_thai": "KHONG_HOP_LE"}), "Xóa bộ lọc")

        # Detail (including status history), edit form, delete confirm, status confirm badges & buttons.
        stopped_detail = self.client.get(
            reverse("books:catalog_detail", kwargs={"group": "the-loai", "code": stopped_code})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng sử dụng</span>', stopped_detail)
        self.assertNotIn("badge--danger", stopped_detail)
        self.assertIn("btn--danger-outline", stopped_detail)
        self.assertIsNone(solid_danger_re.search(stopped_detail))

        edit_html = self.client.get(
            reverse("books:catalog_update", kwargs={"group": "the-loai", "code": stopped_code})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng sử dụng</span>', edit_html)
        self.assertIsNone(solid_danger_re.search(edit_html))

        delete_html = self.client.get(
            reverse("books:catalog_delete", kwargs={"group": "the-loai", "code": stopped_code})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng sử dụng</span>', delete_html)
        self.assertIsNotNone(solid_danger_re.search(delete_html))

        status_html = self.client.get(
            reverse("books:catalog_discontinue", kwargs={"group": "the-loai", "code": active_code})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--success">Đang sử dụng</span>', status_html)
        # Discontinuing a catalog item is reversible: uses primary button and warning alert box.
        self.assertIsNone(solid_danger_re.search(status_html))
        self.assertIn("btn--primary", status_html)
        self.assertIn('<div class="alert alert--warning" role="alert">', status_html)

        # Reactivating a catalog item uses primary button and informational status box (role="status").
        reactivate_html = self.client.get(
            reverse("books:catalog_reactivate", kwargs={"group": "the-loai", "code": stopped_code})
        ).content.decode("utf-8")
        self.assertIsNone(solid_danger_re.search(reactivate_html))
        self.assertIn("btn--primary", reactivate_html)
        self.assertIn('<div class="alert alert--info" role="status">', reactivate_html)
        self.assertNotIn('role="alert"', reactivate_html)

        # Inventory staff on nha-xuat-ban tab sees non-dot "Chỉ xem" and no management actions.
        inv_user = _make_user("ui_cat_inv", roles=(INVENTORY,))
        self.client.force_login(inv_user)
        pub_res = self.client.get(reverse("books:catalog_list", kwargs={"group": "nha-xuat-ban"}))
        self.assertContains(pub_res, '<span class="badge badge--muted">Chỉ xem</span>', html=True)
        self.assertContains(pub_res, pub_code)
        self.assertNotContains(pub_res, "btn--danger-outline")
        self.assertNotContains(pub_res, "Thêm nhà xuất bản")
