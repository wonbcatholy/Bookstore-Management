"""Tests tồn kho (CN11): model, service cộng/trừ tồn, áp dụng phiếu nhập, trang tra cứu."""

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

        res = self.client.get(reverse("inventory:stock"), {"q": "Sách Tồn Kho"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, '<nav class="pagination"')
        self.assertContains(res, 'pagination__item--current" aria-current="page">1</span>')
        self.assertContains(res, ">Sau</a>")
        self.assertContains(res, "page=2")
