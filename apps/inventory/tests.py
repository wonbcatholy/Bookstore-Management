"""Tests tồn kho (CN11): model, service cộng/trừ tồn, áp dụng phiếu nhập, trang tra cứu."""

import html as html_lib
import re
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.models import NhaXuatBan, Sach, TrangThaiKinhDoanh

from . import services
from .models import TonKho

User = get_user_model()


def _tao_sach(ma, ten, isbn, nxb, **extra):
    return Sach.objects.create(
        ma_sach=ma,
        isbn=isbn,
        ten_sach=ten,
        nam_xuat_ban=2024,
        gia_ban_hien_hanh=100000,
        nha_xuat_ban=nxb,
        **extra,
    )


class FakePhieuNhap:
    """Giả lập PhieuNhap (CN10) với đúng các thuộc tính service cần."""

    def __init__(self, trang_thai="DA_XAC_NHAN", da_ap_dung_ton_kho=False):
        self.trang_thai = trang_thai
        self.da_ap_dung_ton_kho = da_ap_dung_ton_kho
        self.saved_fields = []

    def save(self, update_fields=None):
        self.saved_fields.append(tuple(update_fields or ()))


class InventoryDataMixin:
    @classmethod
    def setUpTestData(cls):
        cls.nxb = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="NXB Test")
        cls.s1 = _tao_sach("S01", "Lập trình Python", "9780306406157", cls.nxb)
        cls.s2 = _tao_sach("S02", "Cơ sở dữ liệu", "9781861972712", cls.nxb)
        cls.s3 = _tao_sach(
            "S03", "Sách ngừng bán", "9780470059029", cls.nxb,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
        )

    def ton(self, ma):
        return TonKho.objects.get(sach_id=ma).so_luong_ton


class TonKhoModelTests(InventoryDataMixin, TestCase):
    def test_new_book_gets_zero_stock_row(self):
        self.assertEqual(TonKho.objects.count(), 3)
        self.assertEqual(self.ton("S01"), 0)

    def test_negative_stock_rejected_by_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                TonKho.objects.filter(sach_id="S01").update(so_luong_ton=-1)


class TonKhoServiceTests(InventoryDataMixin, TestCase):
    def test_cong_ton_merges_duplicate_lines(self):
        ket_qua = services.cong_ton_kho([("S01", 3), ("S02", 5), ("S01", 2)])
        self.assertEqual(self.ton("S01"), 5)
        self.assertEqual(self.ton("S02"), 5)
        self.assertEqual(ket_qua[0], services.KetQuaCapNhatTon("S01", 0, 5))

    def test_invalid_quantity_rejected(self):
        for so_luong in (0, -1, 1.5, True):
            with self.subTest(so_luong=so_luong):
                with self.assertRaises(services.SoLuongKhongHopLeError):
                    services.cong_ton_kho({"S01": so_luong})
        with self.assertRaises(services.SoLuongKhongHopLeError):
            services.cong_ton_kho({})
        self.assertEqual(self.ton("S01"), 0)

    def test_unknown_book_rolls_back_whole_transaction(self):
        with self.assertRaises(services.SachKhongHopLeError):
            services.cong_ton_kho({"S01": 5, "KHONG_CO": 1})
        self.assertEqual(self.ton("S01"), 0)

    def test_creates_missing_stock_row_for_existing_book(self):
        TonKho.objects.filter(sach_id="S02").delete()
        services.cong_ton_kho({"S02": 4})
        self.assertEqual(self.ton("S02"), 4)

    def test_tru_ton_and_insufficient_stock(self):
        services.cong_ton_kho({"S01": 5, "S02": 1})
        services.tru_ton_kho({"S01": 2})
        self.assertEqual(self.ton("S01"), 3)

        with self.assertRaises(services.KhongDuTonError) as ctx:
            services.tru_ton_kho({"S01": 1, "S02": 2})
        self.assertEqual(ctx.exception.thieu, {"S02": (2, 1)})
        # Không giữ thay đổi một phần: S01 vẫn 3.
        self.assertEqual(self.ton("S01"), 3)
        self.assertEqual(self.ton("S02"), 1)

    def test_kiem_tra_du_ton_does_not_change_stock(self):
        services.cong_ton_kho({"S01": 2})
        services.kiem_tra_du_ton({"S01": 2})
        with self.assertRaises(services.KhongDuTonError):
            services.kiem_tra_du_ton({"S01": 3})
        with self.assertRaises(services.SachKhongHopLeError):
            services.kiem_tra_du_ton({"KHONG_CO": 1})
        self.assertEqual(self.ton("S01"), 2)

    def test_lay_so_luong_ton(self):
        services.cong_ton_kho({"S01": 7})
        self.assertEqual(services.lay_so_luong_ton("S01"), 7)
        with self.assertRaises(services.SachKhongHopLeError):
            services.lay_so_luong_ton("KHONG_CO")


class ApDungPhieuNhapTests(InventoryDataMixin, TestCase):
    def test_confirmed_receipt_adds_stock_once(self):
        phieu = FakePhieuNhap()
        services.ap_dung_phieu_nhap(phieu, [("S01", 10), ("S02", 4)])
        self.assertTrue(phieu.da_ap_dung_ton_kho)
        self.assertEqual(phieu.saved_fields, [("da_ap_dung_ton_kho",)])
        self.assertEqual(self.ton("S01"), 10)

        with self.assertRaises(services.DaApDungTonKhoError):
            services.ap_dung_phieu_nhap(phieu, [("S01", 10)])
        self.assertEqual(self.ton("S01"), 10)

    def test_draft_receipt_does_not_add_stock(self):
        phieu = FakePhieuNhap(trang_thai="NHAP")
        with self.assertRaises(services.PhieuChuaXacNhanError):
            services.ap_dung_phieu_nhap(phieu, [("S01", 10)])
        self.assertFalse(phieu.da_ap_dung_ton_kho)
        self.assertEqual(self.ton("S01"), 0)

    def test_failed_receipt_keeps_flag_false_and_stock_unchanged(self):
        phieu = FakePhieuNhap()
        with self.assertRaises(services.SoLuongKhongHopLeError):
            services.ap_dung_phieu_nhap(phieu, [("S01", 10), ("S02", 0)])
        self.assertFalse(phieu.da_ap_dung_ton_kho)
        self.assertEqual(self.ton("S01"), 0)


class StockListViewTests(InventoryDataMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.users = {}
        for role in (ADMIN, SALES, INVENTORY):
            user = User.objects.create_user(username=f"u_{role}".replace(" ", "_"), password="Password@123")
            user.groups.add(Group.objects.get(name=role))
            cls.users[role] = user
        cls.no_role = User.objects.create_user(username="no_role", password="Password@123")
        services.cong_ton_kho({"S01": 8})

    def _codes(self, response):
        return [s.ma_sach for s in response.context["books"]]

    def test_anonymous_redirected(self):
        response = self.client.get(reverse("inventory:stock"))
        self.assertEqual(response.status_code, 302)

    def test_all_three_roles_can_view(self):
        for role, user in self.users.items():
            with self.subTest(role=role):
                self.client.force_login(user)
                response = self.client.get(reverse("inventory:stock"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self._codes(response), ["S01", "S02", "S03"])

    def test_user_without_role_forbidden(self):
        self.client.force_login(self.no_role)
        self.assertEqual(self.client.get(reverse("inventory:stock")).status_code, 403)

    def test_search_and_filters(self):
        self.client.force_login(self.users[SALES])
        url = reverse("inventory:stock")
        self.assertEqual(self._codes(self.client.get(url, {"q": "python"})), ["S01"])
        self.assertEqual(self._codes(self.client.get(url, {"q": "978-1861972712"})), ["S02"])
        self.assertEqual(self._codes(self.client.get(url, {"tinh_trang_ton": "het_hang"})), ["S02", "S03"])
        self.assertEqual(self._codes(self.client.get(url, {"tinh_trang_ton": "con_hang"})), ["S01"])
        self.assertEqual(
            self._codes(self.client.get(url, {"trang_thai_kinh_doanh": TrangThaiKinhDoanh.NGUNG_KINH_DOANH})),
            ["S03"],
        )

    def test_search_title_ignores_case_and_vietnamese_marks(self):
        self.client.force_login(self.users[SALES])
        url = reverse("inventory:stock")
        cases = {"lập trình": ["S01"], "CƠ SỞ": ["S02"], "co so du lieu": ["S02"]}
        for keyword, expected in cases.items():
            with self.subTest(keyword=keyword):
                self.assertEqual(self._codes(self.client.get(url, {"q": keyword})), expected)

    def test_page_is_read_only(self):
        self.client.force_login(self.users[ADMIN])
        response = self.client.get(reverse("inventory:stock"))
        rows = {s.ma_sach: s.ton_kho.so_luong_ton for s in response.context["books"]}
        self.assertEqual(rows["S01"], 8)
        self.assertNotContains(response, 'name="so_luong_ton"')

    def test_sidebar_links_to_stock_page(self):
        self.client.force_login(self.users[INVENTORY])
        response = self.client.get(reverse("inventory:stock"))
        items = [i for s in response.context["nav_sections"] for i in s["items"]]
        stock = next(i for i in items if i["slug"] == "stock")
        self.assertEqual(stock["url"], reverse("inventory:stock"))
        self.assertTrue(stock["is_active"])

    def test_stock_list_uses_unified_pagination(self):
        self.client.force_login(self.users[INVENTORY])
        single = self.client.get(reverse("inventory:stock"))
        self.assertNotContains(single, '<nav class="pagination"')

        for idx in range(1, 25):
            Sach.objects.create(
                ma_sach=f"STKP{idx:03d}",
                isbn=f"978604800{idx:04d}",
                ten_sach=f"Sách Tồn Kho {idx:02d}",
                nam_xuat_ban=2025,
                gia_ban_hien_hanh=50000,
                nha_xuat_ban=self.nxb,
            )

        stock_url = reverse("inventory:stock")
        res = self.client.get(stock_url, {"q": "Sách Tồn Kho"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, '<nav class="pagination"')
        self.assertContains(res, 'pagination__item--current" aria-current="page">1</span>')
        self.assertContains(res, ">Sau</a>")

        body = res.content.decode("utf-8")
        next_match = re.search(
            r'<a[^>]*class="[^"]*pagination__nav[^"]*"[^>]*href="([^"]+)"[^>]*>Sau</a>',
            body,
        )
        self.assertIsNotNone(next_match)
        next_href = html_lib.unescape(next_match.group(1))
        next_params = parse_qs(urlparse(next_href).query)
        self.assertEqual(next_params.get("page"), ["2"])
        self.assertEqual(next_params.get("q"), ["Sách Tồn Kho"])

        page2_match = re.search(
            r'<a[^>]*class="pagination__item"[^>]*href="([^"]+)"[^>]*>2</a>',
            body,
        )
        self.assertIsNotNone(page2_match)
        page2_params = parse_qs(urlparse(html_lib.unescape(page2_match.group(1))).query)
        self.assertEqual(page2_params.get("page"), ["2"])
        self.assertEqual(page2_params.get("q"), ["Sách Tồn Kho"])

        page2_res = self.client.get(f"{stock_url}{next_href}" if next_href.startswith("?") else next_href)
        self.assertEqual(page2_res.status_code, 200)
        self.assertContains(page2_res, 'pagination__item--current" aria-current="page">2</span>')
        self.assertEqual(self._codes(page2_res), ["STKP021", "STKP022", "STKP023", "STKP024"])

    def test_stock_list_redesign_badges_primary_cell_filters_and_summary(self):
        self.client.force_login(self.users[ADMIN])
        TonKho.objects.filter(sach_id="S03").delete()

        url = reverse("inventory:stock")
        res = self.client.get(url)
        html = res.content.decode("utf-8")

        self.assertIn("list-filter-bar", html)
        self.assertIn("list-results-card", html)
        self.assertIn("list-table--cards", html)
        self.assertIn('role="table"', html)
        self.assertIn('role="columnheader"', html)
        self.assertIn('role="cell"', html)
        self.assertIn('data-label="Tồn"', html)
        self.assertIn("Hiển thị <strong>1–3</strong> trong tổng số <strong>3</strong> đầu sách.", html)

        # Primary cell combines title + "code, ISBN", and title is NOT a link.
        self.assertIn("Lập trình Python", html)
        self.assertIn("S01", html)
        self.assertIn("9780306406157", html)
        self.assertNotIn('<a href=', html.split("<tbody", 1)[1].split("</tbody>", 1)[0])

        # Dot badges: active green, discontinued neutral, 0 stock and missing TonKho both show red Hết hàng.
        self.assertIn('<span class="badge badge--dot badge--success">Đang kinh doanh</span>', html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng kinh doanh</span>', html)
        self.assertEqual(
            html.count('<span class="badge badge--dot badge--danger">Hết hàng</span>'),
            2,
        )
        self.assertNotIn("Chưa xác định", html)
        self.assertNotIn("Sắp hết", html)
        self.assertFalse(TonKho.objects.filter(sach_id="S03").exists())

        # Clear button visibility across unfiltered, empty, active, and invalid filters.
        self.assertNotIn("Xóa bộ lọc", html)
        empty_res = self.client.get(url, {"q": "   ", "trang_thai_kinh_doanh": "", "tinh_trang_ton": ""})
        self.assertNotContains(empty_res, "Xóa bộ lọc")
        filtered_res = self.client.get(url, {"q": "python"})
        self.assertContains(filtered_res, "Xóa bộ lọc")
        self.assertContains(
            filtered_res,
            "Tìm thấy <strong>1</strong> đầu sách phù hợp (hiển thị 1–1).",
            html=True,
        )
        invalid_res = self.client.get(url, {"tinh_trang_ton": "khong_hop_le"})
        self.assertContains(invalid_res, "Xóa bộ lọc")

    def test_missing_stock_row_treated_as_zero_in_filters_and_has_no_per_row_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.client.force_login(self.users[ADMIN])
        url = reverse("inventory:stock")

        # S01 has stock 8; S02 has stock 0; S03 has NO TonKho row.
        TonKho.objects.filter(sach_id="S03").delete()

        with CaptureQueriesContext(connection) as base_queries:
            res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertNotContains(res, "Chưa xác định")
        self.assertEqual(
            res.content.decode("utf-8").count('<span class="badge badge--dot badge--danger">Hết hàng</span>'),
            2,
        )
        self.assertFalse(TonKho.objects.filter(sach_id="S03").exists())

        # Adding more books without TonKho rows must not increase the SQL query count.
        extra_codes = []
        for idx in range(4, 8):
            code = f"S0{idx}"
            _tao_sach(code, f"Sách thiếu tồn {idx}", f"97860490000{idx:02d}", self.nxb)
            extra_codes.append(code)
        TonKho.objects.filter(sach_id__in=extra_codes).delete()

        with CaptureQueriesContext(connection) as more_queries:
            res_more = self.client.get(url)
        self.assertEqual(res_more.status_code, 200)
        self.assertEqual(len(more_queries), len(base_queries))
        self.assertEqual(
            TonKho.objects.filter(sach_id__in=["S03", *extra_codes]).count(),
            0,
        )

        # "Hết hàng" returns both stock=0 (S02) and missing TonKho rows (S03, S04..S07).
        out_res = self.client.get(url, {"tinh_trang_ton": "het_hang"})
        self.assertEqual(self._codes(out_res), ["S02", "S03", *extra_codes])
        self.assertNotContains(out_res, "Chưa xác định")
        self.assertEqual(
            TonKho.objects.filter(sach_id__in=["S03", *extra_codes]).count(),
            0,
        )

        # "Còn hàng" returns only stock > 0 (S01).
        in_res = self.client.get(url, {"tinh_trang_ton": "con_hang"})
        self.assertEqual(self._codes(in_res), ["S01"])
