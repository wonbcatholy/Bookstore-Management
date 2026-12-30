"""Tests hóa đơn (CN14, S8-T02) và thanh toán tích hợp tồn kho/điểm (CN16, S8-T04)."""

import csv
import io
import os
import shutil
import sqlite3
import tempfile
import threading
from datetime import datetime
from unittest import mock, skipUnless

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import DatabaseError, IntegrityError, OperationalError, connection, connections, transaction
from django.db.utils import DatabaseErrorWrapper
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.models import NhaXuatBan, Sach, TrangThaiKinhDoanh
from apps.common.models import NhatKyThaoTac
from apps.customers.models import KhachHang, LichSuDiem, TrangThaiKhachHang
from apps.inventory.models import TonKho
from apps.inventory.services import KhongDuTonError

from . import services
from .models import ChiTietHoaDon, HoaDon, PhuongThucThanhToan, ThanhToan, TrangThaiChungTu, TrangThaiThanhToan
from .services import DongHoaDon

User = get_user_model()
PASSWORD = "Password@123"
# Giờ cố định (sát nửa đêm) để mọi lần lập hóa đơn trong test cùng một ngày dù test chạy lúc nào.
THOI_DIEM_CO_DINH = datetime(2026, 3, 15, 23, 59, 59)
TIEN_TO_CO_DINH = f"HD{THOI_DIEM_CO_DINH:%Y%m%d}"


def _ghim_dong_ho(thoi_diem=THOI_DIEM_CO_DINH):
    """Ghim đồng hồ qua ``django.utils.timezone.now`` (``localdate()`` cũng đọc hàm này)."""
    moc = timezone.make_aware(thoi_diem) if timezone.is_naive(thoi_diem) else thoi_diem
    return mock.patch("django.utils.timezone.now", return_value=moc)


class SalesTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        nxb = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="NXB Test")
        cls.s1 = Sach.objects.create(
            ma_sach="S01", isbn="9780306406157", ten_sach="Lập trình Python",
            nam_xuat_ban=2024, gia_ban_hien_hanh=100000, nha_xuat_ban=nxb,
        )
        cls.s2 = Sach.objects.create(
            ma_sach="S02", isbn="9780131103627", ten_sach="Cấu trúc dữ liệu",
            nam_xuat_ban=2023, gia_ban_hien_hanh=55000, nha_xuat_ban=nxb,
        )
        cls.users = {}
        for role in (ADMIN, SALES, INVENTORY):
            user = User.objects.create_user(username=f"u_{role}".replace(" ", "_"), password=PASSWORD)
            user.groups.add(Group.objects.get(name=role))
            cls.users[role] = user
        cls.sales = cls.users[SALES]
        cls.admin = cls.users[ADMIN]
        cls.sales2 = User.objects.create_user(username="sales2", password=PASSWORD)
        cls.sales2.groups.add(Group.objects.get(name=SALES))
        cls.khach = KhachHang.objects.create(ho_ten="Nguyễn Văn A", so_dien_thoai="0901234567")

    def setUp(self):
        TonKho.objects.filter(sach_id="S01").update(so_luong_ton=10)
        TonKho.objects.filter(sach_id="S02").update(so_luong_ton=5)

    def ton(self, ma):
        return TonKho.objects.get(sach_id=ma).so_luong_ton

    def lap(self, ma_gio_hang="GH1", nguoi_lap=None, dong=None, **kwargs):
        return services.lap_hoa_don(
            nguoi_lap=nguoi_lap or self.sales,
            ma_gio_hang=ma_gio_hang,
            dong_hang=dong or [DongHoaDon("S01", 2, 100000), DongHoaDon("S02", 1, 55000)],
            **kwargs,
        )

    def tra(self, hoa_don, so_tien=None, phuong_thuc=PhuongThucThanhToan.TIEN_MAT, **kwargs):
        return services.ghi_nhan_thanh_toan(
            ma_hoa_don=hoa_don.pk,
            nguoi_thuc_hien=kwargs.pop("nguoi", self.sales),
            phuong_thuc=phuong_thuc,
            so_tien_khach_tra=hoa_don.tong_thanh_toan if so_tien is None else so_tien,
            **kwargs,
        )


class LapHoaDonTests(SalesTestBase):
    def test_creates_confirmed_unpaid_invoice_with_snapshot_lines(self):
        hd = self.lap(ma_khach_hang=self.khach.pk, tham_so_diem=10000)
        self.assertRegex(hd.ma_hoa_don, r"^HD\d{8}0001$")
        self.assertEqual(hd.trang_thai_chung_tu, TrangThaiChungTu.DA_XAC_NHAN)
        self.assertEqual(hd.trang_thai_thanh_toan, TrangThaiThanhToan.CHUA_THANH_TOAN)
        self.assertEqual((hd.tong_tien_hang, hd.tong_giam_gia, hd.tong_thanh_toan), (255000, 0, 255000))
        self.assertEqual(hd.khach_hang, self.khach)
        self.assertEqual(hd.tham_so_diem_da_chot, 10000)
        dong = list(hd.chi_tiet.values_list("sach_id", "so_luong", "don_gia_da_ghi_nhan", "thanh_tien", "ten_sach_da_ghi_nhan"))
        self.assertEqual(dong, [("S01", 2, 100000, 200000, "Lập trình Python"), ("S02", 1, 55000, 55000, "Cấu trúc dữ liệu")])
        # BF-01: lập hóa đơn chưa giảm tồn.
        self.assertEqual((self.ton("S01"), self.ton("S02")), (10, 5))
        self.assertTrue(NhatKyThaoTac.objects.filter(ma_doi_tuong=hd.pk, hanh_dong="LAP_HOA_DON").exists())

    def test_sequential_codes_and_retail_customer(self):
        with _ghim_dong_ho():
            a = self.lap("GH1")
            b = self.lap("GH2", dong=[DongHoaDon("S01", 1, 100000)])
        self.assertEqual((a.pk, b.pk), (f"{TIEN_TO_CO_DINH}0001", f"{TIEN_TO_CO_DINH}0002"))
        self.assertIsNone(b.khach_hang)
        self.assertIsNone(b.tham_so_diem_da_chot)

    def test_duplicate_lines_are_merged(self):
        hd = self.lap(dong=[DongHoaDon("S01", 1, 100000), ("S01", 2, 100000)])
        self.assertEqual(list(hd.chi_tiet.values_list("so_luong", flat=True)), [3])

    def test_af06_resubmit_does_not_create_duplicate(self):
        hd = self.lap("GH1")
        with self.assertRaises(services.HoaDonDaTonTaiError) as ctx:
            self.lap("GH1")
        self.assertEqual(ctx.exception.hoa_don, hd)
        self.assertEqual(HoaDon.objects.count(), 1)

    def test_af02_empty_cart_and_invalid_quantity(self):
        for dong in ([], [DongHoaDon("S01", 0, 100000)], [DongHoaDon("S01", -1, 100000)], [DongHoaDon("S01", 1.5, 100000)]):
            with self.subTest(dong=dong), self.assertRaises(services.GiaoDichKhongHopLeError):
                services.lap_hoa_don(nguoi_lap=self.sales, ma_gio_hang="GH", dong_hang=dong)
        self.assertFalse(HoaDon.objects.exists())

    def test_af03_unknown_or_discontinued_book(self):
        with self.assertRaises(services.GiaoDichKhongHopLeError):
            self.lap(dong=[DongHoaDon("S99", 1, 1000)])
        Sach.objects.filter(pk="S02").update(trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH)
        with self.assertRaises(services.GiaoDichKhongHopLeError) as ctx:
            self.lap()
        self.assertIn("ngừng kinh doanh", ctx.exception.message)
        self.assertFalse(HoaDon.objects.exists())

    def test_af03_quantity_over_stock(self):
        with self.assertRaises(services.GiaoDichKhongHopLeError) as ctx:
            self.lap(dong=[DongHoaDon("S02", 6, 55000)])
        self.assertIn("Không đủ tồn kho", ctx.exception.message)
        self.assertFalse(HoaDon.objects.exists())

    def test_af05_missing_or_inactive_customer(self):
        with self.assertRaises(services.GiaoDichKhongHopLeError):
            self.lap(ma_khach_hang="KH9999")
        KhachHang.objects.filter(pk=self.khach.pk).update(trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG)
        with self.assertRaises(services.GiaoDichKhongHopLeError) as ctx:
            self.lap(ma_khach_hang=self.khach.pk)
        self.assertIn("khách lẻ", ctx.exception.message)
        self.assertFalse(HoaDon.objects.exists())

    def test_af04_price_change_detection_and_chosen_price_kept(self):
        dong = [DongHoaDon("S01", 1, 90000), DongHoaDon("S02", 1, 55000)]
        thay_doi = services.kiem_tra_thay_doi_gia(dong)
        self.assertEqual([(t.ma_sach, t.gia_cu, t.gia_moi) for t in thay_doi], [("S01", 90000, 100000)])
        hd = self.lap(dong=dong)  # người lập chọn giữ giá cũ
        self.assertEqual(hd.chi_tiet.get(sach_id="S01").don_gia_da_ghi_nhan, 90000)
        # Giá/tên sách đổi sau đó không làm đổi hóa đơn đã xác nhận.
        Sach.objects.filter(pk="S01").update(gia_ban_hien_hanh=150000, ten_sach="Tên mới")
        line = HoaDon.objects.get(pk=hd.pk).chi_tiet.get(sach_id="S01")
        self.assertEqual((line.don_gia_da_ghi_nhan, line.ten_sach_da_ghi_nhan), (90000, "Lập trình Python"))

    def test_af09_failure_while_saving_lines_keeps_nothing(self):
        with mock.patch("apps.sales.services.ChiTietHoaDon.objects.bulk_create", side_effect=DatabaseError("boom")):
            with self.assertRaises(DatabaseError):
                self.lap()
        self.assertFalse(HoaDon.objects.exists())

    def test_database_rejects_inconsistent_totals(self):
        hd = self.lap()
        with self.assertRaises(IntegrityError), transaction.atomic():
            HoaDon.objects.filter(pk=hd.pk).update(tong_thanh_toan=1)


class ThanhToanTests(SalesTestBase):
    def test_cash_payment_marks_paid_reduces_stock_and_adds_points(self):
        hd = self.lap(ma_khach_hang=self.khach.pk, tham_so_diem=10000)
        kq = self.tra(hd, so_tien=300000)
        hd.refresh_from_db()
        self.assertEqual(hd.trang_thai_thanh_toan, TrangThaiThanhToan.PAID)
        self.assertEqual(kq.tien_tra_lai, 45000)
        tt = ThanhToan.objects.get(hoa_don=hd)
        self.assertEqual((tt.so_tien_khach_tra, tt.so_tien_thuc_thu, tt.tien_tra_lai), (300000, 255000, 45000))
        self.assertEqual(tt.ma_thanh_toan, "TT" + hd.pk[2:])
        self.assertEqual((self.ton("S01"), self.ton("S02")), (8, 4))
        self.khach.refresh_from_db()
        self.assertEqual(self.khach.diem_hien_tai, 25)
        lich_su = LichSuDiem.objects.get(ma_nguon_phat_sinh=hd.pk)
        self.assertEqual((lich_su.so_diem_thay_doi, lich_su.hoa_don_id), (25, hd.pk))
        self.assertTrue(NhatKyThaoTac.objects.filter(ma_doi_tuong=hd.pk, hanh_dong="GHI_NHAN_THANH_TOAN").exists())

    def test_transfer_requires_exact_amount_and_confirmation(self):
        hd = self.lap()
        with self.assertRaises(services.SoTienKhongHopLeError) as ctx:
            self.tra(hd, phuong_thuc=PhuongThucThanhToan.CHUYEN_KHOAN)
        self.assertEqual(ctx.exception.field, "da_xac_nhan_nhan_tien")
        with self.assertRaises(services.SoTienKhongHopLeError):
            self.tra(hd, so_tien=hd.tong_thanh_toan + 1, phuong_thuc=PhuongThucThanhToan.CHUYEN_KHOAN, da_xac_nhan_nhan_tien=True)
        kq = self.tra(hd, phuong_thuc=PhuongThucThanhToan.CHUYEN_KHOAN, da_xac_nhan_nhan_tien=True)
        self.assertEqual(kq.tien_tra_lai, 0)

    def test_af05_underpayment_records_nothing(self):
        hd = self.lap()
        with self.assertRaises(services.SoTienKhongHopLeError) as ctx:
            self.tra(hd, so_tien=200000)
        self.assertEqual(ctx.exception.con_thieu, 55000)
        hd.refresh_from_db()
        self.assertEqual(hd.trang_thai_thanh_toan, TrangThaiThanhToan.CHUA_THANH_TOAN)
        self.assertFalse(ThanhToan.objects.exists())
        self.assertEqual(self.ton("S01"), 10)

    def test_af04_invalid_amount_or_method(self):
        hd = self.lap()
        for kwargs in ({"so_tien": 0}, {"so_tien": -5}, {"so_tien": True}, {"phuong_thuc": "THE"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(services.SoTienKhongHopLeError):
                self.tra(hd, **kwargs)
        self.assertFalse(ThanhToan.objects.exists())

    def test_af03_second_payment_rejected_without_double_stock_or_points(self):
        hd = self.lap(ma_khach_hang=self.khach.pk, tham_so_diem=10000)
        self.tra(hd)
        with self.assertRaises(services.HoaDonDaThanhToanError):
            self.tra(hd)
        self.assertEqual(ThanhToan.objects.count(), 1)
        self.assertEqual(self.ton("S01"), 8)
        self.khach.refresh_from_db()
        self.assertEqual(self.khach.diem_hien_tai, 25)

    def test_af07_insufficient_stock_at_payment_rolls_back(self):
        hd = self.lap(ma_khach_hang=self.khach.pk, tham_so_diem=10000)
        TonKho.objects.filter(sach_id="S02").update(so_luong_ton=0)
        with self.assertRaises(KhongDuTonError):
            self.tra(hd)
        hd.refresh_from_db()
        self.assertEqual(hd.trang_thai_thanh_toan, TrangThaiThanhToan.CHUA_THANH_TOAN)
        self.assertFalse(ThanhToan.objects.exists())
        self.assertEqual(self.ton("S01"), 10)  # dòng đủ tồn cũng không bị trừ
        self.assertFalse(LichSuDiem.objects.exists())

    def test_af08_failure_after_stock_update_rolls_back_everything(self):
        hd = self.lap(ma_khach_hang=self.khach.pk, tham_so_diem=10000)
        with mock.patch("apps.sales.services.diem_services.cong_diem_ban_hang", side_effect=DatabaseError("boom")):
            with self.assertRaises(DatabaseError):
                self.tra(hd)
        hd.refresh_from_db()
        self.assertEqual(hd.trang_thai_thanh_toan, TrangThaiThanhToan.CHUA_THANH_TOAN)
        self.assertFalse(ThanhToan.objects.exists())
        self.assertEqual((self.ton("S01"), self.ton("S02")), (10, 5))
        # Thực hiện lại sau khi khắc phục: thành công đúng một lần.
        self.tra(hd)
        self.assertEqual(self.ton("S01"), 8)

    def test_inactive_customer_at_payment_gets_no_points_but_payment_completes(self):
        hd = self.lap(ma_khach_hang=self.khach.pk, tham_so_diem=10000)
        KhachHang.objects.filter(pk=self.khach.pk).update(trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG)
        kq = self.tra(hd)
        self.assertIsNone(kq.ket_qua_diem)
        self.assertIn("ngừng hoạt động", kq.ghi_chu_diem)
        self.assertFalse(LichSuDiem.objects.exists())

    def test_small_invoice_or_no_rate_gives_no_points(self):
        hd = self.lap(dong=[DongHoaDon("S02", 1, 55000)], ma_khach_hang=self.khach.pk, tham_so_diem=100000)
        self.assertIsNone(self.tra(hd).ket_qua_diem)
        hd2 = self.lap("GH2", dong=[DongHoaDon("S02", 1, 55000)], ma_khach_hang=self.khach.pk)
        self.assertIsNone(self.tra(hd2).ket_qua_diem)
        self.assertFalse(LichSuDiem.objects.exists())

    def test_cancelled_or_missing_invoice_cannot_be_paid(self):
        with self.assertRaises(services.HoaDonKhongTonTaiError):
            services.ghi_nhan_thanh_toan(ma_hoa_don="HD0", nguoi_thuc_hien=self.sales, phuong_thuc="TIEN_MAT", so_tien_khach_tra=1)
        hd = self.lap()
        HoaDon.objects.filter(pk=hd.pk).update(trang_thai_chung_tu=TrangThaiChungTu.DA_HUY)
        with self.assertRaises(services.TrangThaiHoaDonKhongHopLeError):
            self.tra(hd)

    def test_database_allows_only_one_payment_per_invoice(self):
        hd = self.lap()
        self.tra(hd)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ThanhToan.objects.create(
                ma_thanh_toan="TTX", hoa_don=hd, phuong_thuc="TIEN_MAT",
                so_tien_khach_tra=1, so_tien_thuc_thu=1, tien_tra_lai=0, nguoi_thu=self.sales,
            )


class HoaDonViewTests(SalesTestBase):
    def setUp(self):
        super().setUp()
        self.hd_own = self.lap("GH1", ma_khach_hang=self.khach.pk, tham_so_diem=10000)
        self.hd_other = self.lap("GH2", nguoi_lap=self.sales2, dong=[DongHoaDon("S02", 1, 55000)])

    def login(self, user):
        self.client.force_login(user)

    def test_requires_login_and_role(self):
        url = reverse("sales:invoice_list")
        self.assertEqual(self.client.get(url).status_code, 302)
        for user in (self.users[INVENTORY], User.objects.create_user(username="no_role", password=PASSWORD)):
            self.login(user)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.get(reverse("sales:invoice_detail", args=[self.hd_own.pk])).status_code, 403)

    def test_sales_sees_only_own_invoices(self):
        self.login(self.sales)
        response = self.client.get(reverse("sales:invoice_list"))
        self.assertContains(response, self.hd_own.pk)
        self.assertNotContains(response, self.hd_other.pk)
        self.assertNotContains(response, "Xuất danh sách")
        self.assertEqual(self.client.get(reverse("sales:invoice_detail", args=[self.hd_other.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("sales:invoice_print", args=[self.hd_other.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("sales:invoice_list") + "?export=csv").status_code, 403)

    def test_admin_sees_all_and_exports_list(self):
        self.login(self.admin)
        response = self.client.get(reverse("sales:invoice_list"))
        self.assertContains(response, self.hd_own.pk)
        self.assertContains(response, self.hd_other.pk)
        export = self.client.get(reverse("sales:invoice_list") + "?export=csv")
        self.assertEqual(export["Content-Type"], "text/csv; charset=utf-8")
        body = export.content.decode("utf-8-sig")
        self.assertIn(self.hd_own.pk, body)
        self.assertIn("Khách lẻ", body)

    def test_search_filters(self):
        self.login(self.admin)
        url = reverse("sales:invoice_list")
        response = self.client.get(url, {"q": "0901234567"})
        self.assertContains(response, self.hd_own.pk)
        self.assertNotContains(response, self.hd_other.pk)
        response = self.client.get(url, {"trang_thai": "PAID"})
        self.assertContains(response, "Không có hóa đơn phù hợp")
        response = self.client.get(url, {"tu_ngay": "2026-12-20", "den_ngay": "2026-12-01"})
        self.assertContains(response, "Đến ngày phải sau")

    def test_search_customer_name_ignores_case_and_vietnamese_marks(self):
        self.login(self.admin)
        url = reverse("sales:invoice_list")
        for keyword in ("nguyễn văn", "NGUYỄN", "nguyen van a"):
            with self.subTest(keyword=keyword):
                response = self.client.get(url, {"q": keyword})
                self.assertContains(response, self.hd_own.pk)
                self.assertNotContains(response, self.hd_other.pk)

    def test_detail_print_and_export_use_saved_data(self):
        Sach.objects.filter(pk="S01").update(ten_sach="Tên mới", gia_ban_hien_hanh=999000)
        self.login(self.sales)
        detail = self.client.get(reverse("sales:invoice_detail", args=[self.hd_own.pk]))
        self.assertContains(detail, "Lập trình Python")
        self.assertNotContains(detail, "Tên mới")
        self.assertContains(detail, "255.000 ₫")
        self.assertContains(detail, "Chuyển thanh toán")
        printed = self.client.get(reverse("sales:invoice_print", args=[self.hd_own.pk]))
        self.assertContains(printed, "HÓA ĐƠN BÁN HÀNG")
        self.assertContains(printed, "Chưa thanh toán")
        export = self.client.get(reverse("sales:invoice_export", args=[self.hd_own.pk]))
        self.assertIn("Lập trình Python", export.content.decode("utf-8-sig"))
        self.assertEqual(self.client.get(reverse("sales:invoice_detail", args=["HD404"])).status_code, 404)
        # BF-04: in/xuất không đổi trạng thái hay tồn kho.
        self.hd_own.refresh_from_db()
        self.assertEqual(self.hd_own.trang_thai_thanh_toan, TrangThaiThanhToan.CHUA_THANH_TOAN)
        self.assertEqual(self.ton("S01"), 10)

    def test_payment_page_cash_flow(self):
        self.login(self.sales)
        url = reverse("sales:invoice_payment", args=[self.hd_own.pk])
        self.assertContains(self.client.get(url), "Xác nhận thanh toán")
        response = self.client.post(url, {"phuong_thuc": "TIEN_MAT", "so_tien_khach_tra": "200000"})
        self.assertContains(response, "Khách còn thiếu 55.000 ₫")
        response = self.client.post(url, {"phuong_thuc": "TIEN_MAT", "so_tien_khach_tra": "300.000"})
        self.assertContains(response, "Chỉ nhập chữ số")
        response = self.client.post(url, {"phuong_thuc": "TIEN_MAT", "so_tien_khach_tra": "300000"}, follow=True)
        self.assertRedirects(response, reverse("sales:invoice_detail", args=[self.hd_own.pk]))
        self.assertContains(response, "Tiền trả lại khách: 45.000 ₫")
        self.assertContains(response, "Cộng 25 điểm")
        self.assertEqual(self.ton("S01"), 8)
        # Gửi lại: không ghi nhận thêm.
        response = self.client.post(url, {"phuong_thuc": "TIEN_MAT", "so_tien_khach_tra": "300000"}, follow=True)
        self.assertContains(response, "đã được thanh toán")
        self.assertEqual(ThanhToan.objects.count(), 1)
        self.assertEqual(self.ton("S01"), 8)

    def test_payment_page_insufficient_stock_message(self):
        TonKho.objects.filter(sach_id="S01").update(so_luong_ton=1)
        self.login(self.sales)
        url = reverse("sales:invoice_payment", args=[self.hd_own.pk])
        response = self.client.post(url, {"phuong_thuc": "TIEN_MAT", "so_tien_khach_tra": "255000"})
        self.assertContains(response, "tồn kho giữ nguyên")
        self.assertFalse(ThanhToan.objects.exists())

    def test_payment_only_by_creator_sales(self):
        url = reverse("sales:invoice_payment", args=[self.hd_own.pk])
        self.login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.login(self.sales2)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"phuong_thuc": "TIEN_MAT", "so_tien_khach_tra": "255000"}).status_code, 403)
        self.assertFalse(ThanhToan.objects.exists())

    def test_customer_detail_shows_purchase_history_for_admin(self):
        url = reverse("customers:detail", args=[self.khach.pk])
        self.login(self.admin)
        self.assertContains(self.client.get(url), self.hd_own.pk)
        self.login(self.sales)
        self.assertNotContains(self.client.get(url), self.hd_own.pk)

    def test_menu_links_to_invoice_list(self):
        self.login(self.sales)
        self.assertContains(self.client.get(reverse("sales:invoice_list")), f'href="{reverse("sales:invoice_list")}"')

    def test_document_and_payment_statuses_are_shown_separately_everywhere(self):
        import re
        from django.template.loader import render_to_string
        from .forms import ThanhToanForm

        # 1. Cancelled + PAID invoice
        hd_cancel_paid = self.lap("GH_CANCEL_PAID", ma_khach_hang=self.khach.pk)
        self.tra(hd_cancel_paid)
        HoaDon.objects.filter(pk=hd_cancel_paid.pk).update(
            trang_thai_chung_tu=TrangThaiChungTu.DA_HUY
        )

        # 2. Cancelled + UNPAID invoice
        hd_cancel_unpaid = self.lap("GH_CANCEL_UNPAID", ma_khach_hang=self.khach.pk)
        HoaDon.objects.filter(pk=hd_cancel_unpaid.pk).update(
            trang_thai_chung_tu=TrangThaiChungTu.DA_HUY
        )

        # 3. Draft (NHAP) + UNPAID invoice
        hd_draft = self.lap("GH_DRAFT", ma_khach_hang=self.khach.pk)
        HoaDon.objects.filter(pk=hd_draft.pk).update(
            trang_thai_chung_tu=TrangThaiChungTu.NHAP
        )

        # 4. Confirmed (DA_XAC_NHAN) + PAID invoice
        hd_confirmed_paid = self.lap("GH_CONF_PAID", ma_khach_hang=self.khach.pk)
        self.tra(hd_confirmed_paid)

        badge_paid = '<span class="badge badge--dot badge--success">Đã thanh toán</span>'
        badge_unpaid = '<span class="badge badge--dot badge--warning">Chưa thanh toán</span>'
        badge_cancelled = '<span class="badge badge--dot badge--neutral">Đã hủy</span>'
        badge_draft = '<span class="badge badge--dot badge--warning">Nháp</span>'
        badge_confirmed = '<span class="badge badge--dot badge--success">Đã xác nhận</span>'

        def row_html(page_html: str, invoice_code: str) -> str:
            match = re.search(
                rf"<tr\b[^>]*>(?:(?!</tr)[\s\S])*?{re.escape(invoice_code)}(?:(?!</tr)[\s\S])*?</tr>",
                page_html,
            )
            self.assertIsNotNone(match, f"Row for {invoice_code} not found")
            return match.group(0)

        self.login(self.admin)

        # Invoice list: DA_XAC_NHAN shows payment only; DA_HUY & NHAP show both badges.
        list_html = self.client.get(reverse("sales:invoice_list")).content.decode("utf-8")
        r_cancel_paid = row_html(list_html, hd_cancel_paid.pk)
        self.assertIn(badge_cancelled, r_cancel_paid)
        self.assertIn(badge_paid, r_cancel_paid)

        r_cancel_unpaid = row_html(list_html, hd_cancel_unpaid.pk)
        self.assertIn(badge_cancelled, r_cancel_unpaid)
        self.assertIn(badge_unpaid, r_cancel_unpaid)

        r_draft = row_html(list_html, hd_draft.pk)
        self.assertIn(badge_draft, r_draft)
        self.assertIn(badge_unpaid, r_draft)

        r_conf_paid = row_html(list_html, hd_confirmed_paid.pk)
        self.assertIn(badge_paid, r_conf_paid)
        self.assertNotIn(badge_confirmed, r_conf_paid)
        self.assertNotIn(badge_cancelled, r_conf_paid)

        # Customer detail recent-invoices table: same rule.
        cust_html = self.client.get(
            reverse("customers:detail", args=[self.khach.pk])
        ).content.decode("utf-8")
        c_cancel_paid = row_html(cust_html, hd_cancel_paid.pk)
        self.assertIn(badge_cancelled, c_cancel_paid)
        self.assertIn(badge_paid, c_cancel_paid)
        c_cancel_unpaid = row_html(cust_html, hd_cancel_unpaid.pk)
        self.assertIn(badge_cancelled, c_cancel_unpaid)
        self.assertIn(badge_unpaid, c_cancel_unpaid)
        c_draft = row_html(cust_html, hd_draft.pk)
        self.assertIn(badge_draft, c_draft)
        self.assertIn(badge_unpaid, c_draft)
        c_conf_paid = row_html(cust_html, hd_confirmed_paid.pk)
        self.assertIn(badge_paid, c_conf_paid)
        self.assertNotIn(badge_confirmed, c_conf_paid)

        # Invoice detail: "Chứng từ" row has document badge, "Thanh toán" row has payment badge only.
        detail_cp = self.client.get(
            reverse("sales:invoice_detail", args=[hd_cancel_paid.pk])
        ).content.decode("utf-8")
        self.assertRegex(
            detail_cp,
            rf"<dt>Chứng từ</dt>\s*<dd>\s*{re.escape(badge_cancelled)}\s*</dd>",
        )
        self.assertRegex(
            detail_cp,
            rf"<dt>Thanh toán</dt>\s*<dd>\s*{re.escape(badge_paid)}\s*</dd>",
        )

        detail_cu = self.client.get(
            reverse("sales:invoice_detail", args=[hd_cancel_unpaid.pk])
        ).content.decode("utf-8")
        self.assertRegex(
            detail_cu,
            rf"<dt>Chứng từ</dt>\s*<dd>\s*{re.escape(badge_cancelled)}\s*</dd>",
        )
        self.assertRegex(
            detail_cu,
            rf"<dt>Thanh toán</dt>\s*<dd>\s*{re.escape(badge_unpaid)}\s*</dd>",
        )
        self.assertIn("Hóa đơn đã hủy và chưa được thanh toán.", detail_cu)
        self.assertNotIn("Tồn kho chỉ giảm khi thanh toán thành công", detail_cu)

        detail_draft = self.client.get(
            reverse("sales:invoice_detail", args=[hd_draft.pk])
        ).content.decode("utf-8")
        self.assertRegex(
            detail_draft,
            rf"<dt>Chứng từ</dt>\s*<dd>\s*{re.escape(badge_draft)}\s*</dd>",
        )
        self.assertRegex(
            detail_draft,
            rf"<dt>Thanh toán</dt>\s*<dd>\s*{re.escape(badge_unpaid)}\s*</dd>",
        )
        self.assertIn("Hóa đơn đang ở trạng thái nháp và chưa được thanh toán.", detail_draft)
        self.assertNotIn("Tồn kho chỉ giảm khi thanh toán thành công", detail_draft)

        detail_own = self.client.get(
            reverse("sales:invoice_detail", args=[self.hd_own.pk])
        ).content.decode("utf-8")
        self.assertRegex(
            detail_own,
            rf"<dt>Chứng từ</dt>\s*<dd>\s*{re.escape(badge_confirmed)}\s*</dd>",
        )
        self.assertRegex(
            detail_own,
            rf"<dt>Thanh toán</dt>\s*<dd>\s*{re.escape(badge_unpaid)}\s*</dd>",
        )
        self.assertIn("Tồn kho chỉ giảm khi thanh toán thành công", detail_own)

        # Print view: cancelled shows Đã hủy + payment, draft shows Nháp + payment, confirmed prints as today.
        print_cp = self.client.get(reverse("sales:invoice_print", args=[hd_cancel_paid.pk]))
        self.assertContains(print_cp, '<span class="stamp cancelled">Đã hủy</span>', html=True)
        self.assertContains(print_cp, '<span class="stamp paid">Đã thanh toán</span>', html=True)

        print_cu = self.client.get(reverse("sales:invoice_print", args=[hd_cancel_unpaid.pk]))
        self.assertContains(print_cu, '<span class="stamp cancelled">Đã hủy</span>', html=True)
        self.assertContains(print_cu, '<span class="stamp unpaid">Chưa thanh toán</span>', html=True)

        print_draft = self.client.get(reverse("sales:invoice_print", args=[hd_draft.pk]))
        self.assertContains(print_draft, '<span class="stamp draft">Nháp</span>', html=True)
        self.assertContains(print_draft, '<span class="stamp unpaid">Chưa thanh toán</span>', html=True)

        print_conf = self.client.get(reverse("sales:invoice_print", args=[hd_confirmed_paid.pk]))
        self.assertContains(print_conf, '<span class="stamp paid">Đã thanh toán</span>', html=True)
        self.assertNotContains(print_conf, "Đã xác nhận")
        self.assertNotContains(print_conf, "Đã hủy")
        self.assertNotContains(print_conf, "Nháp")

        # Payment page template uses separate status badges too.
        hd_cancel_paid.refresh_from_db()
        pay_tpl = render_to_string(
            "sales/invoice_payment.html",
            {
                "hoa_don": hd_cancel_paid,
                "form": ThanhToanForm(),
                "con_thieu": 0,
                "tien_mat": PhuongThucThanhToan.TIEN_MAT,
                "chuyen_khoan": PhuongThucThanhToan.CHUYEN_KHOAN,
            },
        )
        self.assertIn(badge_cancelled, pay_tpl)
        self.assertIn(badge_paid, pay_tpl)

        # Invoice list CSV export appends "Chứng từ" as the last column.
        csv_res = self.client.get(reverse("sales:invoice_list") + "?export=csv")
        rows = list(csv.reader(io.StringIO(csv_res.content.decode("utf-8-sig"), newline="")))
        self.assertEqual(
            rows[0],
            ["Mã hóa đơn", "Thời gian lập", "Nhân viên lập", "Khách hàng", "Tổng thanh toán", "Thanh toán", "Chứng từ"],
        )
        by_code = {row[0]: row for row in rows[1:]}
        self.assertEqual(by_code[hd_cancel_paid.pk][5:], ["Đã thanh toán", "Đã hủy"])
        self.assertEqual(by_code[hd_cancel_unpaid.pk][5:], ["Chưa thanh toán", "Đã hủy"])
        self.assertEqual(by_code[hd_draft.pk][5:], ["Chưa thanh toán", "Nháp"])
        self.assertEqual(by_code[hd_confirmed_paid.pk][5:], ["Đã thanh toán", "Đã xác nhận"])

    def test_payment_form_button_order_and_submit_disable_js(self):
        self.login(self.sales)
        res = self.client.get(reverse("sales:invoice_payment", args=[self.hd_own.pk]))
        self.assertEqual(res.status_code, 200)
        html = res.content.decode("utf-8")
        submit_idx = html.index('id="payment-submit"')
        back_idx = html.index(">Quay lại</a>")
        self.assertLess(submit_idx, back_idx)
        self.assertIn('getElementById("payment-submit")', html)
        self.assertIn("button.disabled = true;", html)

    def test_invoice_list_filter_has_no_error_summary_and_wraps_mobile_customer_value(self):
        from django.template.loader import render_to_string
        from .forms import HoaDonSearchForm

        self.login(self.admin)
        # Mobile card rule: customer name + code wrapped in one .list-table__value element.
        res_ok = self.client.get(reverse("sales:invoice_list"))
        self.assertContains(
            res_ok,
            f'<span class="list-table__value">{self.khach.ho_ten} <span class="list-table__code">{self.khach.ma_khach_hang}</span></span>',
            html=True,
        )

        # GET filter errors appear at the field with no focus-stealing error summary.
        res_err = self.client.get(
            reverse("sales:invoice_list"),
            {"tu_ngay": "2026-12-20", "den_ngay": "2026-12-01"},
        )
        self.assertEqual(res_err.status_code, 200)
        self.assertNotContains(res_err, "data-error-summary")
        self.assertNotContains(res_err, "data-error-summary-autofocus")
        self.assertContains(res_err, 'id="id_den_ngay_error"')
        self.assertContains(res_err, "Đến ngày phải sau hoặc bằng Từ ngày.")

        # Non-field errors on the search form remain visible if ever produced.
        nfe_form = HoaDonSearchForm(data={})
        self.assertTrue(nfe_form.is_valid())
        nfe_form.add_error(None, "Lỗi lọc tổng quát.")
        rendered = render_to_string(
            "sales/invoice_list.html",
            {
                "search_form": nfe_form,
                "page_obj": res_err.context["page_obj"],
                "invoices": [],
                "is_filtered": True,
                "is_admin": True,
                "query_string": "",
                "export_query": "export=csv",
            },
        )
        self.assertIn("Lỗi lọc tổng quát.", rendered)
        self.assertNotIn("data-error-summary", rendered)

    def test_invoice_navigation_preserves_vietnamese_filters_and_page_through_detail_print_and_payment(self):
        import html as html_lib
        import re
        from urllib.parse import parse_qs, urlparse

        TonKho.objects.filter(sach_id="S01").update(so_luong_ton=100)
        vn_customer = KhachHang.objects.create(
            ho_ten="Nguyễn Thị Thảo", so_dien_thoai="0988776655"
        )
        own_invoices = []
        for idx in range(25):
            own_invoices.append(
                self.lap(
                    f"GH_NAV_{idx:02d}",
                    nguoi_lap=self.sales,
                    dong=[DongHoaDon("S01", 1, 100000)],
                    ma_khach_hang=vn_customer.pk,
                )
            )
        # Another sales user's invoice for the same Vietnamese customer must stay hidden/403.
        other_vn_inv = self.lap(
            "GH_NAV_OTHER",
            nguoi_lap=self.sales2,
            dong=[DongHoaDon("S01", 1, 100000)],
            ma_khach_hang=vn_customer.pk,
        )

        self.login(self.sales)
        list_url = reverse("sales:invoice_list")
        filter_params = {
            "q": "Nguyễn Thị Thảo",
            "trang_thai": TrangThaiThanhToan.CHUA_THANH_TOAN,
            "tu_ngay": "2020-01-01",
            "den_ngay": "2099-12-31",
            "page": "2",
        }
        page2_res = self.client.get(list_url, filter_params)
        self.assertEqual(page2_res.status_code, 200)
        self.assertEqual(page2_res.context["page_obj"].number, 2)
        self.assertNotContains(page2_res, other_vn_inv.pk)

        # Sales staff cannot open another sales staff's invoice even with filter params.
        self.assertEqual(
            self.client.get(
                reverse("sales:invoice_detail", args=[other_vn_inv.pk]),
                filter_params,
            ).status_code,
            403,
        )

        page2_html = page2_res.content.decode("utf-8")
        target_invoice = page2_res.context["invoices"][0]
        link_match = re.search(
            rf'<a[^>]*href="([^"]+)"[^>]*>{re.escape(target_invoice.pk)}</a>',
            page2_html,
        )
        self.assertIsNotNone(link_match)
        detail_href = html_lib.unescape(link_match.group(1))
        parsed_detail = urlparse(detail_href)
        self.assertEqual(
            parsed_detail.path,
            reverse("sales:invoice_detail", args=[target_invoice.pk]),
        )
        expected_qs = {k: [v] for k, v in filter_params.items()}
        self.assertEqual(parse_qs(parsed_detail.query), expected_qs)

        # Open detail -> "Danh sách" returns to filtered page 2.
        detail_res = self.client.get(detail_href)
        self.assertEqual(detail_res.status_code, 200)
        detail_html = detail_res.content.decode("utf-8")

        def extract_button_href(body: str, label: str) -> str:
            match = re.search(
                rf'<a[^>]*href="([^"]+)"[^>]*>{re.escape(label)}</a>', body
            )
            self.assertIsNotNone(match, f"Button/link {label!r} not found")
            return html_lib.unescape(match.group(1))

        back_list_href = extract_button_href(detail_html, "Danh sách")
        self.assertEqual(urlparse(back_list_href).path, list_url)
        self.assertEqual(parse_qs(urlparse(back_list_href).query), expected_qs)
        back_list_res = self.client.get(back_list_href)
        self.assertEqual(back_list_res.status_code, 200)
        self.assertEqual(back_list_res.context["page_obj"].number, 2)
        self.assertContains(back_list_res, target_invoice.pk)

        # Detail -> Print -> "Quay lại" preserves context back to detail -> list.
        print_href = extract_button_href(detail_html, "In hóa đơn")
        self.assertEqual(
            urlparse(print_href).path,
            reverse("sales:invoice_print", args=[target_invoice.pk]),
        )
        self.assertEqual(parse_qs(urlparse(print_href).query), expected_qs)
        print_res = self.client.get(print_href)
        self.assertEqual(print_res.status_code, 200)
        print_back_href = extract_button_href(print_res.content.decode("utf-8"), "Quay lại")
        self.assertEqual(
            urlparse(print_back_href).path,
            reverse("sales:invoice_detail", args=[target_invoice.pk]),
        )
        self.assertEqual(parse_qs(urlparse(print_back_href).query), expected_qs)

        # Detail -> Payment -> "Quay lại" preserves context, and POST redirect preserves context.
        pay_href = extract_button_href(detail_html, "Chuyển thanh toán")
        self.assertEqual(
            urlparse(pay_href).path,
            reverse("sales:invoice_payment", args=[target_invoice.pk]),
        )
        self.assertEqual(parse_qs(urlparse(pay_href).query), expected_qs)
        pay_get = self.client.get(pay_href)
        self.assertEqual(pay_get.status_code, 200)
        pay_back_href = extract_button_href(pay_get.content.decode("utf-8"), "Quay lại")
        self.assertEqual(
            urlparse(pay_back_href).path,
            reverse("sales:invoice_detail", args=[target_invoice.pk]),
        )
        self.assertEqual(parse_qs(urlparse(pay_back_href).query), expected_qs)

        pay_post = self.client.post(
            pay_href,
            {"phuong_thuc": PhuongThucThanhToan.TIEN_MAT, "so_tien_khach_tra": "100000"},
        )
        self.assertEqual(pay_post.status_code, 302)
        redirect_target = urlparse(pay_post["Location"])
        self.assertEqual(
            redirect_target.path,
            reverse("sales:invoice_detail", args=[target_invoice.pk]),
        )
        self.assertEqual(parse_qs(redirect_target.query), expected_qs)

        # Re-opening payment for an already-paid invoice redirects to detail keeping context.
        already_paid_res = self.client.get(pay_href)
        self.assertEqual(already_paid_res.status_code, 302)
        self.assertEqual(parse_qs(urlparse(already_paid_res["Location"]).query), expected_qs)

        # Opening payment for a cancelled invoice redirects to detail keeping context.
        cancelled_inv = own_invoices[0]
        HoaDon.objects.filter(pk=cancelled_inv.pk).update(
            trang_thai_chung_tu=TrangThaiChungTu.DA_HUY
        )
        cancel_pay_res = self.client.get(
            reverse("sales:invoice_payment", args=[cancelled_inv.pk]),
            filter_params,
        )
        self.assertEqual(cancel_pay_res.status_code, 302)
        self.assertEqual(parse_qs(urlparse(cancel_pay_res["Location"]).query), expected_qs)

    def test_invoice_navigation_drops_malicious_or_malformed_context_and_direct_open_stays_plain(self):
        import html as html_lib
        import re

        self.login(self.sales)
        list_url = reverse("sales:invoice_list")
        detail_url = reverse("sales:invoice_detail", args=[self.hd_own.pk])
        print_url = reverse("sales:invoice_print", args=[self.hd_own.pk])
        pay_url = reverse("sales:invoice_payment", args=[self.hd_own.pk])

        # Direct open with no context -> plain list / plain detail URLs.
        self.assertContains(self.client.get(detail_url), f'href="{list_url}"')
        self.assertContains(self.client.get(print_url), f'href="{detail_url}"')
        self.assertContains(self.client.get(pay_url), f'href="{detail_url}"')

        # Malicious & malformed query parameters are silently dropped and never cause 500 or open redirect.
        malicious_params = {
            "next": "https://evil.example/phish",
            "return_url": "//evil.example",
            "export": "csv",
            "trang_thai": "KHONG_HOP_LE",
            "tu_ngay": "9999-99-99",
            "den_ngay": "not-a-date",
            "page": "999999999999999999999999999",
            "unknown": "dropme",
        }
        for url, expected_target, label in (
            (detail_url, list_url, "Danh sách"),
            (print_url, detail_url, "Quay lại"),
            (pay_url, detail_url, "Quay lại"),
        ):
            with self.subTest(url=url):
                res = self.client.get(url, malicious_params)
                self.assertEqual(res.status_code, 200)
                body = res.content.decode("utf-8")
                match = re.search(
                    rf'<a[^>]*href="([^"]+)"[^>]*>{re.escape(label)}</a>', body
                )
                self.assertIsNotNone(match)
                self.assertEqual(html_lib.unescape(match.group(1)), expected_target)
                self.assertNotIn("evil.example", body)
                self.assertNotIn("dropme", body)

        # Edge malformed params: inverted date range, negative/zero/one page, overlong keyword, NUL byte.
        for bad_params in (
            {"tu_ngay": "2026-12-31", "den_ngay": "2026-01-01", "page": "-5"},
            {"page": "0"},
            {"page": "1"},
            {"page": "abc"},
            {"q": "x" * 200},
            {"q": "abc\x00def"},
        ):
            with self.subTest(bad_params=bad_params):
                res = self.client.get(detail_url, bad_params)
                self.assertEqual(res.status_code, 200)
                match = re.search(r'<a[^>]*href="([^"]+)"[^>]*>Danh sách</a>', res.content.decode("utf-8"))
                self.assertIsNotNone(match)
                self.assertEqual(html_lib.unescape(match.group(1)), list_url)

    def test_invoice_list_non_iso_valid_date_is_preserved_in_iso_across_all_links_and_csv(self):
        import html as html_lib
        import re
        from urllib.parse import parse_qs, urlparse

        tz = timezone.get_current_timezone()
        before_dt = timezone.make_aware(datetime(2026, 12, 10, 10, 0, 0), tz)
        inside_dt = timezone.make_aware(datetime(2026, 12, 21, 10, 0, 0), tz)
        after_dt = timezone.make_aware(datetime(2026, 12, 28, 10, 0, 0), tz)

        # Put baseline invoices outside the target date window.
        HoaDon.objects.filter(pk__in=[self.hd_own.pk, self.hd_other.pk]).update(ngay_lap=before_dt)
        hd_after = self.lap("GH_AFTER_WIN", dong=[DongHoaDon("S02", 1, 55000)])
        HoaDon.objects.filter(pk=hd_after.pk).update(ngay_lap=after_dt)

        # Create 22 invoices inside [2026-12-20, 2026-12-25] so results span 2 pages.
        TonKho.objects.filter(sach_id="S01").update(so_luong_ton=100)
        inside_pks = set()
        for idx in range(22):
            hd = self.lap(f"GH_IN_WIN_{idx:02d}", dong=[DongHoaDon("S01", 1, 100000)])
            HoaDon.objects.filter(pk=hd.pk).update(ngay_lap=inside_dt)
            inside_pks.add(hd.pk)

        self.login(self.admin)
        list_url = reverse("sales:invoice_list")
        # dd/mm/yyyy dates accepted by HoaDonSearchForm and preserved across links & CSV.
        res = self.client.get(
            list_url,
            {"tu_ngay": "20/12/2026", "den_ngay": "25/12/2026"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context["page_obj"].paginator.count, 22)
        body = res.content.decode("utf-8")

        # 1. Pagination link to page 2 carries both dates in ISO form.
        page2_match = re.search(
            r'<a[^>]*class="pagination__item"[^>]*href="([^"]+)"[^>]*>2</a>', body
        )
        self.assertIsNotNone(page2_match)
        page2_href = html_lib.unescape(page2_match.group(1))
        self.assertEqual(
            parse_qs(urlparse(page2_href).query),
            {"tu_ngay": ["2026-12-20"], "den_ngay": ["2026-12-25"], "page": ["2"]},
        )
        page2_res = self.client.get(f"{list_url}{page2_href}")
        self.assertEqual(page2_res.status_code, 200)
        self.assertEqual(page2_res.context["page_obj"].number, 2)
        self.assertEqual(page2_res.context["page_obj"].paginator.count, 22)
        self.assertTrue(all(inv.pk in inside_pks for inv in page2_res.context["invoices"]))

        # 2. Row -> detail -> "Danh sách" keeps the ISO dates and page 2.
        page2_inv = page2_res.context["invoices"][0]
        detail_match = re.search(
            rf'<a[^>]*href="([^"]+)"[^>]*>{re.escape(page2_inv.pk)}</a>',
            page2_res.content.decode("utf-8"),
        )
        self.assertIsNotNone(detail_match)
        detail_href = html_lib.unescape(detail_match.group(1))
        self.assertEqual(
            parse_qs(urlparse(detail_href).query),
            {"tu_ngay": ["2026-12-20"], "den_ngay": ["2026-12-25"], "page": ["2"]},
        )
        detail_res = self.client.get(detail_href)
        back_match = re.search(
            r'<a[^>]*href="([^"]+)"[^>]*>Danh sách</a>',
            detail_res.content.decode("utf-8"),
        )
        self.assertIsNotNone(back_match)
        back_href = html_lib.unescape(back_match.group(1))
        self.assertEqual(urlparse(back_href).path, list_url)
        self.assertEqual(
            parse_qs(urlparse(back_href).query),
            {"tu_ngay": ["2026-12-20"], "den_ngay": ["2026-12-25"], "page": ["2"]},
        )

        # 3. "Xuất danh sách (CSV)" link carries the ISO dates and exports ONLY filtered invoices.
        csv_match = re.search(
            r'<a[^>]*href="([^"]+)"[^>]*>Xuất danh sách \(CSV\)</a>', body
        )
        self.assertIsNotNone(csv_match)
        csv_href = html_lib.unescape(csv_match.group(1))
        self.assertEqual(
            parse_qs(urlparse(csv_href).query),
            {"tu_ngay": ["2026-12-20"], "den_ngay": ["2026-12-25"], "export": ["csv"]},
        )
        csv_res = self.client.get(f"{list_url}{csv_href}")
        self.assertEqual(csv_res.status_code, 200)
        csv_rows = list(csv.reader(io.StringIO(csv_res.content.decode("utf-8-sig"), newline="")))
        exported_codes = {row[0] for row in csv_rows[1:]}
        self.assertEqual(exported_codes, inside_pks)
        self.assertNotIn(self.hd_own.pk, exported_codes)
        self.assertNotIn(hd_after.pk, exported_codes)

        # 4. Invalid list filter keeps CSV export empty (never widens export).
        inv_res = self.client.get(
            list_url,
            {"tu_ngay": "25/12/2026", "den_ngay": "20/12/2026", "next": "https://evil.example"},
        )
        inv_csv_match = re.search(
            r'<a[^>]*href="([^"]+)"[^>]*>Xuất danh sách \(CSV\)</a>',
            inv_res.content.decode("utf-8"),
        )
        self.assertIsNotNone(inv_csv_match)
        inv_csv_href = html_lib.unescape(inv_csv_match.group(1))
        self.assertNotIn("evil.example", inv_csv_href)
        inv_csv_res = self.client.get(f"{list_url}{inv_csv_href}")
        inv_csv_rows = list(
            csv.reader(io.StringIO(inv_csv_res.content.decode("utf-8-sig"), newline=""))
        )
        self.assertEqual(len(inv_csv_rows), 1)

    def test_paid_invoice_without_payment_record_never_says_unpaid_on_detail(self):
        self.login(self.admin)
        for doc_status in (
            TrangThaiChungTu.DA_XAC_NHAN,
            TrangThaiChungTu.DA_HUY,
            TrangThaiChungTu.NHAP,
        ):
            with self.subTest(doc_status=doc_status):
                hd = self.lap(f"GH_PAID_NO_TT_{doc_status}")
                HoaDon.objects.filter(pk=hd.pk).update(
                    trang_thai_chung_tu=doc_status,
                    trang_thai_thanh_toan=TrangThaiThanhToan.PAID,
                )
                self.assertFalse(ThanhToan.objects.filter(hoa_don=hd).exists())
                res = self.client.get(reverse("sales:invoice_detail", args=[hd.pk]))
                self.assertEqual(res.status_code, 200)
                html = res.content.decode("utf-8")
                self.assertIn(
                    '<span class="badge badge--dot badge--success">Đã thanh toán</span>',
                    html,
                )
                self.assertNotIn("chưa được thanh toán", html.lower())
                self.assertIn("Hóa đơn đã được thanh toán", html)

    def test_invoice_filter_dmy_picker_iso_compat_and_invalid_date_messages(self):
        expected_date_error = (
            "Vui lòng nhập ngày theo dạng ngày/tháng/năm, ví dụ 25/12/2026."
        )

        self.login(self.admin)
        list_url = reverse("sales:invoice_list")

        res_get = self.client.get(list_url)
        self.assertEqual(res_get.status_code, 200)
        self.assertContains(res_get, 'data-date-picker="dmy"', count=2)
        self.assertContains(res_get, 'placeholder="dd/mm/yyyy"', count=2)
        self.assertNotContains(res_get, 'type="date"')

        # Valid ISO query string is accepted and rendered back in dd/mm/yyyy.
        res_iso = self.client.get(
            list_url, {"tu_ngay": "2026-12-01", "den_ngay": "2026-12-27"}
        )
        self.assertEqual(res_iso.status_code, 200)
        self.assertContains(res_iso, 'value="01/12/2026"')
        self.assertContains(res_iso, 'value="27/12/2026"')

        # Invalid dates show one Vietnamese dd/mm/yyyy field error and keep typed text.
        for bad_date in ("31/02/2026", "2026-02-30", "abc"):
            with self.subTest(bad_date=bad_date):
                res_bad = self.client.get(list_url, {"tu_ngay": bad_date})
                self.assertEqual(res_bad.status_code, 200)
                self.assertEqual(
                    res_bad.context["search_form"].errors["tu_ngay"],
                    [expected_date_error],
                )
                self.assertEqual(res_bad.context["invoices"], [])
                self.assertContains(res_bad, 'id="id_tu_ngay_error"')
                self.assertContains(res_bad, expected_date_error)
                self.assertContains(res_bad, f'value="{bad_date}"')


class SeedInvoicesTests(TestCase):
    def test_seed_is_idempotent_and_uses_services(self):
        from django.core.management import call_command

        sales_demo = User.objects.create_user(username="sales_demo", password=PASSWORD)
        sales_demo.groups.add(Group.objects.get(name=SALES))
        nxb = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="NXB Test")
        for i in range(7):
            Sach.objects.create(
                ma_sach=f"S{i:02d}", isbn=f"97800000000{i:02d}", ten_sach=f"Sách {i}",
                nam_xuat_ban=2024, gia_ban_hien_hanh=50000, nha_xuat_ban=nxb,
            )
        TonKho.objects.update(so_luong_ton=20)
        call_command("seed_invoices", stdout=mock.MagicMock())
        call_command("seed_invoices", stdout=mock.MagicMock())
        self.assertEqual(HoaDon.objects.count(), 5)
        self.assertEqual(ThanhToan.objects.count(), 3)
        self.assertEqual(TonKho.objects.get(sach_id="S00").so_luong_ton, 18)


class CsvFormulaInjectionTests(SalesTestBase):
    def _parse_csv(self, response):
        body = response.content.decode("utf-8-sig")
        return list(csv.reader(io.StringIO(body, newline="")))

    def test_csv_exports_neutralise_formula_prefixes_and_keep_numbers_unchanged(self):
        nxb = NhaXuatBan.objects.get(pk="NXB01")
        for idx, (code, title, staff_name, cust_code, cust_name) in enumerate([
            ("=S10", "=SUM(A1:A2)", "=cmd|'/C calc'!A0", "=KH1", "Khách A"),
            ("+S11", "+1+1", " +staff", "+KH2", "Khách B"),
            ("-S12", "  -cmd()", "-staff", " -KH3", "Khách C"),
            ("@S13", "@SUM(1,2)", "  @staff", "@KH4", "Khách D"),
            ("S14", "\t=1+1", "\tstaff_tab", "\tKH5", "Khách E"),
            ("S15", " \r=1+1", "\rstaff_cr", " \rKH6", "Khách F"),
        ], start=1):
            book = Sach.objects.create(
                ma_sach=code, isbn=f"97800000010{idx:02d}", ten_sach=title,
                nam_xuat_ban=2024, gia_ban_hien_hanh=40000, nha_xuat_ban=nxb,
            )
            TonKho.objects.filter(sach=book).update(so_luong_ton=10)
            staff = User.objects.create_user(
                username=staff_name if staff_name[0] in ("\t", "\r") else f"staff_{idx}",
                password=PASSWORD,
                first_name="" if staff_name[0] in ("\t", "\r") else staff_name,
            )
            staff.groups.add(Group.objects.get(name=SALES))
            cust = KhachHang.objects.create(
                ma_khach_hang=cust_code,
                ho_ten=cust_name,
                so_dien_thoai=f"09100000{idx:02d}",
            )
            hd = self.lap(
                ma_gio_hang=f"GH_INJ_{idx}",
                nguoi_lap=staff,
                dong=[DongHoaDon(book.pk, 2, 40000)],
                ma_khach_hang=cust.pk,
            )
            if idx == 5:
                tab_book = Sach.objects.create(
                    ma_sach="\tS14", isbn="9780000001991", ten_sach=title,
                    nam_xuat_ban=2024, gia_ban_hien_hanh=40000, nha_xuat_ban=nxb,
                )
                hd.chi_tiet.update(sach=tab_book)
                code = tab_book.pk
            elif idx == 6:
                cr_book = Sach.objects.create(
                    ma_sach=" \rS15", isbn="9780000001992", ten_sach=title,
                    nam_xuat_ban=2024, gia_ban_hien_hanh=40000, nha_xuat_ban=nxb,
                )
                hd.chi_tiet.update(sach=cr_book)
                code = cr_book.pk

            # Single invoice CSV export (tested as creator sales user).
            self.client.force_login(staff)
            single_res = self.client.get(reverse("sales:invoice_export", args=[hd.pk]))
            self.assertEqual(single_res.status_code, 200)
            single_rows = self._parse_csv(single_res)
            by_label = {row[0]: row[1] for row in single_rows if len(row) == 2}
            expected_staff = staff_name.strip() if staff.first_name else staff_name
            self.assertEqual(by_label["Nhân viên lập"], f"'{expected_staff}")
            self.assertEqual(by_label["Khách hàng"], f"'{cust_code} - {cust_name}")
            self.assertEqual(by_label["Tổng tiền hàng"], "80000")
            self.assertEqual(by_label["Giảm giá"], "0")
            self.assertEqual(by_label["Tổng thanh toán"], "80000")
            line_row = single_rows[7]
            self.assertEqual(line_row[0], "1")
            self.assertEqual(line_row[1], f"'{code}")
            self.assertEqual(line_row[2], f"'{title}")
            self.assertEqual(line_row[3:], ["2", "40000", "80000"])

        # Invoice list CSV export (as Admin) plus ordinary row unchanged.
        hd_normal = self.lap("GH_OK", ma_khach_hang=self.khach.pk)
        self.client.force_login(self.admin)
        list_res = self.client.get(reverse("sales:invoice_list") + "?export=csv")
        self.assertEqual(list_res.status_code, 200)
        list_rows = self._parse_csv(list_res)
        rows_by_code = {row[0]: row for row in list_rows[1:]}
        normal_row = rows_by_code[hd_normal.pk]
        self.assertEqual(normal_row[2], self.sales.get_username())
        self.assertEqual(normal_row[3], f"{self.khach.ma_khach_hang} - {self.khach.ho_ten}")
        self.assertEqual(normal_row[4], "255000")
        self.assertEqual(normal_row[5], "Chưa thanh toán")

        for idx in range(1, 7):
            inj_row = rows_by_code[HoaDon.objects.get(ma_gio_hang=f"GH_INJ_{idx}").pk]
            self.assertTrue(inj_row[2].startswith("'"), inj_row[2])
            self.assertTrue(inj_row[3].startswith("'"), inj_row[3])
            self.assertEqual(inj_row[4], "80000")

    def test_csv_exports_neutralise_fullwidth_formula_prefixes(self):
        nxb = NhaXuatBan.objects.get(pk="NXB01")
        cases = [
            ("\uff1dFW1", "\uff1dSUM(A1:A2)", "\uff1dstaff", "\uff1dKH1"),
            ("\uff0bFW2", " \uff0b1+1", " \uff0bstaff", " \uff0bKH2"),
            ("\uff0dFW3", "\u3000\uff0dcmd()", "\uff0dstaff", "\t\uff0dKH3"),
            ("\uff20FW4", "\t\uff20SUM(1,2)", "  \uff20staff", " \r\uff20KH4"),
        ]
        created = []
        for idx, (code, title, staff_name, cust_code) in enumerate(cases, start=1):
            book = Sach.objects.create(
                ma_sach=code, isbn=f"97800000020{idx:02d}", ten_sach=title,
                nam_xuat_ban=2024, gia_ban_hien_hanh=45000, nha_xuat_ban=nxb,
            )
            TonKho.objects.filter(sach=book).update(so_luong_ton=10)
            staff = User.objects.create_user(
                username=f"fw_staff_{idx}", password=PASSWORD, first_name=staff_name,
            )
            staff.groups.add(Group.objects.get(name=SALES))
            cust = KhachHang.objects.create(
                ma_khach_hang=cust_code, ho_ten=f"Khách FW {idx}", so_dien_thoai=f"09200000{idx:02d}",
            )
            hd = self.lap(
                ma_gio_hang=f"GH_FW_{idx}",
                nguoi_lap=staff,
                dong=[DongHoaDon(book.pk, 2, 45000)],
                ma_khach_hang=cust.pk,
            )
            created.append((hd, staff, code, title, staff_name, cust))

            self.client.force_login(staff)
            single_res = self.client.get(reverse("sales:invoice_export", args=[hd.pk]))
            self.assertEqual(single_res.status_code, 200)
            single_rows = self._parse_csv(single_res)
            by_label = {row[0]: row[1] for row in single_rows if len(row) == 2}
            self.assertEqual(by_label["Nhân viên lập"], f"'{staff_name.strip()}")
            self.assertEqual(by_label["Khách hàng"], f"'{cust_code} - Khách FW {idx}")
            self.assertEqual(by_label["Tổng thanh toán"], "90000")
            line_row = single_rows[7]
            self.assertEqual(line_row[1], f"'{code}")
            self.assertEqual(line_row[2], f"'{title}")
            self.assertEqual(line_row[3:], ["2", "45000", "90000"])

        hd_normal = self.lap("GH_FW_OK", ma_khach_hang=self.khach.pk)
        self.client.force_login(self.admin)
        list_res = self.client.get(reverse("sales:invoice_list") + "?export=csv")
        self.assertEqual(list_res.status_code, 200)
        rows_by_code = {row[0]: row for row in self._parse_csv(list_res)[1:]}
        normal_row = rows_by_code[hd_normal.pk]
        self.assertEqual(normal_row[2], self.sales.get_username())
        self.assertEqual(normal_row[3], f"{self.khach.ma_khach_hang} - {self.khach.ho_ten}")
        self.assertEqual(normal_row[4], "255000")
        for hd, _staff, _code, _title, staff_name, cust in created:
            row = rows_by_code[hd.pk]
            self.assertEqual(row[2], f"'{staff_name.strip()}")
            self.assertEqual(row[3], f"'{cust.ma_khach_hang} - {cust.ho_ten}")
            self.assertEqual(row[4], "90000")


class ExtremeDateFilterTests(SalesTestBase):
    def setUp(self):
        super().setUp()
        self.hd_today = self.lap("GH_TODAY")
        self.hd_max = self.lap("GH_MAX", dong=[DongHoaDon("S02", 1, 55000)])
        tz = timezone.get_current_timezone()
        max_dt = timezone.make_aware(datetime(9999, 12, 31, 23, 59, 59), tz)
        HoaDon.objects.filter(pk=self.hd_max.pk).update(ngay_lap=max_dt)

    def test_extreme_den_ngay_and_tu_ngay_do_not_overflow(self):
        self.client.force_login(self.admin)
        url = reverse("sales:invoice_list")

        res_max = self.client.get(url, {"den_ngay": "9999-12-31"})
        self.assertEqual(res_max.status_code, 200)
        self.assertContains(res_max, self.hd_today.pk)
        self.assertContains(res_max, self.hd_max.pk)

        csv_max = self.client.get(url, {"den_ngay": "9999-12-31", "export": "csv"})
        self.assertEqual(csv_max.status_code, 200)
        csv_body = csv_max.content.decode("utf-8-sig")
        self.assertIn(self.hd_today.pk, csv_body)
        self.assertIn(self.hd_max.pk, csv_body)

        res_min = self.client.get(url, {"tu_ngay": "0001-01-01"})
        self.assertEqual(res_min.status_code, 200)
        self.assertContains(res_min, self.hd_today.pk)
        self.assertContains(res_min, self.hd_max.pk)

        csv_min = self.client.get(url, {"tu_ngay": "0001-01-01", "export": "csv"})
        self.assertEqual(csv_min.status_code, 200)
        csv_min_body = csv_min.content.decode("utf-8-sig")
        self.assertIn(self.hd_today.pk, csv_min_body)
        self.assertIn(self.hd_max.pk, csv_min_body)

        res_both = self.client.get(url, {"tu_ngay": "0001-01-01", "den_ngay": "9999-12-31"})
        self.assertEqual(res_both.status_code, 200)
        self.assertContains(res_both, self.hd_today.pk)
        self.assertContains(res_both, self.hd_max.pk)

        res_only_max = self.client.get(url, {"tu_ngay": "9999-12-31", "den_ngay": "9999-12-31"})
        self.assertEqual(res_only_max.status_code, 200)
        self.assertNotContains(res_only_max, self.hd_today.pk)
        self.assertContains(res_only_max, self.hd_max.pk)

        res_only_min = self.client.get(url, {"tu_ngay": "0001-01-01", "den_ngay": "0001-01-01"})
        self.assertEqual(res_only_min.status_code, 200)
        self.assertNotContains(res_only_min, self.hd_today.pk)


class SalesAdminScopeTests(SalesTestBase):
    def setUp(self):
        super().setUp()
        self.hd_own = self.lap("GH_ADM_1", ma_khach_hang=self.khach.pk)
        self.hd_other = self.lap("GH_ADM_2", nguoi_lap=self.sales2, dong=[DongHoaDon("S02", 1, 55000)])
        self.tt_own = self.tra(self.hd_own, nguoi=self.sales).thanh_toan
        self.tt_other = self.tra(self.hd_other, nguoi=self.sales2).thanh_toan

        self.superuser = User.objects.create_superuser("su_sales", "su@example.com", PASSWORD)
        self.admin_staff = User.objects.create_user("admin_staff", password=PASSWORD, is_staff=True)
        self.admin_staff.groups.add(Group.objects.get(name=ADMIN))

        view_perms = Permission.objects.filter(
            content_type__app_label="sales",
            codename__in=["view_hoadon", "view_thanhtoan", "view_chitiethoadon"],
        )
        self.sales.is_staff = True
        self.sales.save(update_fields=["is_staff"])
        self.sales.user_permissions.add(*view_perms)

        self.sales_no_perm = User.objects.create_user("sales_no_perm", password=PASSWORD, is_staff=True)
        self.sales_no_perm.groups.add(Group.objects.get(name=SALES))

        self.inv_staff = self.users[INVENTORY]
        self.inv_staff.is_staff = True
        self.inv_staff.save(update_fields=["is_staff"])
        self.inv_staff.user_permissions.add(*view_perms)

        self.no_role_staff = User.objects.create_user("no_role_staff", password=PASSWORD, is_staff=True)
        self.no_role_staff.user_permissions.add(*view_perms)

    def test_superuser_and_admin_role_see_all_read_only(self):
        for user in (self.superuser, self.admin_staff):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                hd_list = self.client.get(reverse("admin:sales_hoadon_changelist"))
                self.assertEqual(hd_list.status_code, 200)
                self.assertContains(hd_list, self.hd_own.pk)
                self.assertContains(hd_list, self.hd_other.pk)
                self.assertEqual(self.client.get(reverse("admin:sales_hoadon_change", args=[self.hd_other.pk])).status_code, 200)

                tt_list = self.client.get(reverse("admin:sales_thanhtoan_changelist"))
                self.assertEqual(tt_list.status_code, 200)
                self.assertContains(tt_list, self.tt_own.pk)
                self.assertContains(tt_list, self.tt_other.pk)
                self.assertEqual(self.client.get(reverse("admin:sales_thanhtoan_change", args=[self.tt_other.pk])).status_code, 200)

                self.assertEqual(self.client.get(reverse("admin:sales_hoadon_add")).status_code, 403)
                self.assertEqual(self.client.get(reverse("admin:sales_hoadon_delete", args=[self.hd_own.pk])).status_code, 403)
                self.assertEqual(self.client.post(reverse("admin:sales_hoadon_change", args=[self.hd_own.pk]), {}).status_code, 403)
                self.assertEqual(self.client.get(reverse("admin:sales_thanhtoan_add")).status_code, 403)
                self.assertEqual(self.client.get(reverse("admin:sales_thanhtoan_delete", args=[self.tt_own.pk])).status_code, 403)
                self.assertEqual(self.client.post(reverse("admin:sales_thanhtoan_change", args=[self.tt_own.pk]), {}).status_code, 403)

    def test_sales_staff_with_view_perm_sees_only_own_invoices_and_payments(self):
        self.client.force_login(self.sales)

        hd_list = self.client.get(reverse("admin:sales_hoadon_changelist"))
        self.assertEqual(hd_list.status_code, 200)
        self.assertContains(hd_list, self.hd_own.pk)
        self.assertNotContains(hd_list, self.hd_other.pk)

        own_detail = self.client.get(reverse("admin:sales_hoadon_change", args=[self.hd_own.pk]))
        self.assertEqual(own_detail.status_code, 200)
        self.assertContains(own_detail, "Lập trình Python")
        other_detail = self.client.get(reverse("admin:sales_hoadon_change", args=[self.hd_other.pk]), follow=True)
        self.assertRedirects(other_detail, reverse("admin:index"))
        self.assertContains(other_detail, "không tồn tại")
        self.assertNotContains(other_detail, "Cấu trúc dữ liệu")
        self.assertNotContains(other_detail, self.sales2.username)

        tt_list = self.client.get(reverse("admin:sales_thanhtoan_changelist"))
        self.assertEqual(tt_list.status_code, 200)
        self.assertContains(tt_list, self.tt_own.pk)
        self.assertNotContains(tt_list, self.tt_other.pk)

        self.assertEqual(self.client.get(reverse("admin:sales_thanhtoan_change", args=[self.tt_own.pk])).status_code, 200)
        other_tt = self.client.get(reverse("admin:sales_thanhtoan_change", args=[self.tt_other.pk]), follow=True)
        self.assertRedirects(other_tt, reverse("admin:index"))
        self.assertContains(other_tt, "không tồn tại")
        self.assertNotContains(other_tt, "55000")

        # Read-only stays enforced and model-admin permission/queryset checks match scope.
        self.assertEqual(self.client.post(reverse("admin:sales_hoadon_change", args=[self.hd_own.pk]), {}).status_code, 403)
        req = RequestFactory().get("/admin/")
        req.user = self.sales
        hd_admin = admin.site._registry[HoaDon]
        tt_admin = admin.site._registry[ThanhToan]
        self.assertFalse(hd_admin.has_view_permission(req, self.hd_other))
        self.assertEqual(list(hd_admin.get_queryset(req)), [self.hd_own])
        self.assertFalse(tt_admin.has_view_permission(req, self.tt_other))
        self.assertEqual(list(tt_admin.get_queryset(req)), [self.tt_own])

        # Sales staff without Django view permission is still denied.
        self.client.force_login(self.sales_no_perm)
        self.assertEqual(self.client.get(reverse("admin:sales_hoadon_changelist")).status_code, 403)

    def test_other_roles_even_with_view_perm_see_none(self):
        hd_admin = admin.site._registry[HoaDon]
        tt_admin = admin.site._registry[ThanhToan]
        for user in (self.inv_staff, self.no_role_staff):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                for url in (
                    reverse("admin:sales_hoadon_changelist"),
                    reverse("admin:sales_hoadon_change", args=[self.hd_own.pk]),
                    reverse("admin:sales_hoadon_history", args=[self.hd_own.pk]),
                    reverse("admin:sales_thanhtoan_changelist"),
                    reverse("admin:sales_thanhtoan_change", args=[self.tt_own.pk]),
                    reverse("admin:sales_thanhtoan_history", args=[self.tt_own.pk]),
                ):
                    self.assertEqual(self.client.get(url).status_code, 403, url)
                self.assertEqual(self.client.get(reverse("admin:app_list", kwargs={"app_label": "sales"})).status_code, 404)
                req = RequestFactory().get("/admin/")
                req.user = user
                self.assertFalse(hd_admin.has_view_permission(req))
                self.assertFalse(hd_admin.has_view_permission(req, self.hd_own))
                self.assertEqual(list(hd_admin.get_queryset(req)), [])
                self.assertFalse(tt_admin.has_view_permission(req))
                self.assertFalse(tt_admin.has_view_permission(req, self.tt_own))
                self.assertEqual(list(tt_admin.get_queryset(req)), [])

    def test_sales_with_only_view_hoadon_cannot_see_inline_items(self):
        sales_only_hd = User.objects.create_user("sales_only_hd", password=PASSWORD, is_staff=True)
        sales_only_hd.groups.add(Group.objects.get(name=SALES))
        sales_only_hd.user_permissions.add(
            Permission.objects.get(content_type__app_label="sales", codename="view_hoadon")
        )
        hd_self = self.lap("GH_ONLY_HD", nguoi_lap=sales_only_hd)

        self.client.force_login(sales_only_hd)
        own_res = self.client.get(reverse("admin:sales_hoadon_change", args=[hd_self.pk]))
        self.assertEqual(own_res.status_code, 200)
        self.assertContains(own_res, hd_self.pk)
        self.assertNotContains(own_res, "Lập trình Python")
        self.assertNotContains(own_res, "100000")

        # Parent scope and read-only enforcement still hold.
        other_res = self.client.get(reverse("admin:sales_hoadon_change", args=[self.hd_other.pk]), follow=True)
        self.assertRedirects(other_res, reverse("admin:index"))
        self.assertNotContains(other_res, "Cấu trúc dữ liệu")
        self.assertEqual(self.client.post(reverse("admin:sales_hoadon_change", args=[hd_self.pk]), {}).status_code, 403)

        from .admin import ChiTietHoaDonInline

        req = RequestFactory().get("/admin/")
        req.user = sales_only_hd
        self.assertEqual(admin.site._registry[HoaDon].get_inline_instances(req, hd_self), [])
        inline = ChiTietHoaDonInline(HoaDon, admin.site)
        self.assertFalse(inline.has_view_permission(req))
        self.assertFalse(inline.has_view_permission(req, hd_self))
        self.assertEqual(list(inline.get_queryset(req)), [])


class _DuLieuLapHoaDonMixin:
    """Dữ liệu tối thiểu để lập hóa đơn trong ``TransactionTestCase`` (tự dọn sau mỗi test)."""

    # Khôi phục dữ liệu từ data migration (nhóm quyền, ...) sau khi flush.
    serialized_rollback = True

    def tao_du_lieu(self):
        nxb = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="NXB Test")
        Sach.objects.create(
            ma_sach="S01", isbn="9780306406157", ten_sach="Lập trình Python",
            nam_xuat_ban=2024, gia_ban_hien_hanh=100000, nha_xuat_ban=nxb,
        )
        Sach.objects.create(
            ma_sach="S02", isbn="9780131103627", ten_sach="Cấu trúc dữ liệu",
            nam_xuat_ban=2023, gia_ban_hien_hanh=55000, nha_xuat_ban=nxb,
        )
        TonKho.objects.update(so_luong_ton=100)
        self.sales = User.objects.create_user(username="thu_ngan", password=PASSWORD)

    def lap(self, ma_gio_hang="GH1"):
        return services.lap_hoa_don(
            nguoi_lap=self.sales,
            ma_gio_hang=ma_gio_hang,
            dong_hang=[DongHoaDon("S01", 2, 100000), DongHoaDon("S02", 1, 55000)],
        )


def _sinh_ma_that_sau(*truoc):
    """side_effect cho ``HoaDon.sinh_ma_hoa_don``: lần lượt trả/raise ``truoc`` rồi dùng hàm thật."""
    that = HoaDon.sinh_ma_hoa_don
    hang_doi = list(truoc)

    def side_effect(*args, **kwargs):
        if hang_doi:
            gia_tri = hang_doi.pop(0)
            if isinstance(gia_tri, BaseException):
                raise gia_tri
            return gia_tri
        return that(*args, **kwargs)

    return side_effect


class LapHoaDonThuLaiTests(_DuLieuLapHoaDonMixin, TransactionTestCase):
    """Đường thử lại khi sinh mã/lưu hóa đơn gặp IntegrityError hoặc CSDL bị khóa (mock, tất định).

    Dùng ``TransactionTestCase`` vì ``lap_hoa_don`` chỉ chạy lại transaction khi nó là
    transaction ngoài cùng (``TestCase`` bọc mỗi test trong một transaction).
    """

    def setUp(self):
        self.tao_du_lieu()
        patcher = mock.patch("apps.sales.services._cho_truoc_khi_thu_lai")
        self.cho = patcher.start()
        self.addCleanup(patcher.stop)

    def bulk_create_loi(self, *loi):
        """Patch ``bulk_create`` các dòng hóa đơn (chạy SAU khi đã INSERT đầu hóa đơn)."""
        that = ChiTietHoaDon.objects.bulk_create
        hang_doi = list(loi)

        def side_effect(*args, **kwargs):
            if hang_doi:
                raise hang_doi.pop(0)
            return that(*args, **kwargs)

        return mock.patch("apps.sales.services.ChiTietHoaDon.objects.bulk_create", side_effect=side_effect)

    def test_code_collision_integrity_error_is_retried(self):
        with _ghim_dong_ho():
            dau = self.lap("GH1")
            with mock.patch.object(HoaDon, "sinh_ma_hoa_don", side_effect=_sinh_ma_that_sau(dau.pk)) as sinh_ma:
                hd = self.lap("GH2")
        self.assertEqual(sinh_ma.call_count, 2)
        self.assertEqual((dau.pk, hd.pk), (f"{TIEN_TO_CO_DINH}0001", f"{TIEN_TO_CO_DINH}0002"))
        self.assertEqual(HoaDon.objects.count(), 2)
        self.assertEqual(hd.chi_tiet.count(), 2)

    def test_code_collision_retries_exhausted_raises_clear_error(self):
        dau = self.lap("GH1")
        with mock.patch.object(HoaDon, "sinh_ma_hoa_don", return_value=dau.pk) as sinh_ma:
            with self.assertRaises(services.HeThongDangBanError) as ctx:
                self.lap("GH2")
        self.assertEqual(sinh_ma.call_count, services.SO_LAN_THU_SINH_MA)
        self.assertIsInstance(ctx.exception.__cause__, IntegrityError)
        self.assertTrue(ctx.exception.message)
        self.assertEqual(list(HoaDon.objects.values_list("ma_gio_hang", flat=True)), ["GH1"])
        self.assertEqual(NhatKyThaoTac.objects.filter(hanh_dong="LAP_HOA_DON").count(), 1)

    def test_lock_error_in_generator_is_retried(self):
        loi = OperationalError("database is locked")
        with mock.patch.object(HoaDon, "sinh_ma_hoa_don", side_effect=_sinh_ma_that_sau(loi)) as sinh_ma:
            hd = self.lap("GH1")
        self.assertEqual(sinh_ma.call_count, 2)
        self.assertRegex(hd.pk, r"^HD\d{8}0001$")
        self.cho.assert_called_once_with(0)

    def test_lock_error_after_header_insert_retries_whole_transaction(self):
        loi = [OperationalError("database is locked"), OperationalError("database is locked")]
        with self.bulk_create_loi(*loi) as bulk_create:
            hd = self.lap("GH1")
        self.assertEqual(bulk_create.call_count, 3)
        self.assertEqual([c.args for c in self.cho.call_args_list], [(0,), (1,)])
        # Lần lỗi đã rollback cả đầu hóa đơn: chỉ còn đúng một hóa đơn, đủ dòng, một nhật ký.
        self.assertEqual(list(HoaDon.objects.values_list("pk", flat=True)), [hd.pk])
        self.assertRegex(hd.pk, r"^HD\d{8}0001$")
        self.assertEqual(hd.chi_tiet.count(), 2)
        self.assertEqual(NhatKyThaoTac.objects.filter(hanh_dong="LAP_HOA_DON").count(), 1)

    def test_lock_retries_exhausted_raises_clear_error_and_keeps_nothing(self):
        loi = [OperationalError("database is locked") for _ in range(services.SO_LAN_THU_LAP_HOA_DON)]
        with self.bulk_create_loi(*loi) as bulk_create:
            with self.assertRaises(services.HeThongDangBanError) as ctx:
                self.lap("GH1")
        self.assertEqual(bulk_create.call_count, services.SO_LAN_THU_LAP_HOA_DON)
        self.assertEqual(self.cho.call_count, services.SO_LAN_THU_LAP_HOA_DON - 1)
        self.assertIsInstance(ctx.exception.__cause__, OperationalError)
        self.assertIsInstance(ctx.exception, services.HoaDonError)
        self.assertFalse(HoaDon.objects.exists())
        self.assertFalse(ChiTietHoaDon.objects.exists())
        self.assertFalse(NhatKyThaoTac.objects.filter(hanh_dong="LAP_HOA_DON").exists())

    def test_unrelated_operational_error_is_not_retried(self):
        with self.bulk_create_loi(OperationalError("no such table: x")) as bulk_create:
            with self.assertRaisesMessage(OperationalError, "no such table"):
                self.lap("GH1")
        self.assertEqual(bulk_create.call_count, 1)
        self.cho.assert_not_called()
        self.assertFalse(HoaDon.objects.exists())

    def test_no_retry_inside_caller_transaction(self):
        with self.bulk_create_loi(OperationalError("database is locked")) as bulk_create:
            with self.assertRaises(services.HeThongDangBanError), transaction.atomic():
                self.lap("GH1")
        self.assertEqual(bulk_create.call_count, 1)
        self.cho.assert_not_called()
        self.assertFalse(HoaDon.objects.exists())

    def cau_lenh_dau_tien(self, ham):
        """Chạy ``ham`` và trả về câu SQL đầu tiên (bỏ qua BEGIN/SAVEPOINT) cùng kết quả/lỗi."""
        with CaptureQueriesContext(connection) as ctx:
            try:
                ket_qua = ham()
            except services.HoaDonError as error:
                ket_qua = error
        cau_lenh = [
            q["sql"] for q in ctx.captured_queries
            if q["sql"] != "BEGIN" and not q["sql"].startswith(("SAVEPOINT", "RELEASE SAVEPOINT"))
        ]
        return cau_lenh[0], ket_qua

    def assertLaCauKhoaGhi(self, sql):
        bang = connection.ops.quote_name(HoaDon._meta.db_table)
        self.assertTrue(sql.startswith(f"UPDATE {bang} ") and sql.endswith("WHERE 0 = 1"), sql)

    @skipUnless(connection.vendor == "sqlite", "Khóa ghi chỉ áp dụng cho SQLite")
    def test_write_lock_is_first_database_statement(self):
        sql, hd = self.cau_lenh_dau_tien(lambda: self.lap("GH1"))
        self.assertLaCauKhoaGhi(sql)
        self.assertIsInstance(hd, HoaDon)
        # Giỏ đã có hóa đơn: vẫn không đọc gì trước khi lấy khóa, lỗi vẫn là HoaDonDaTonTaiError.
        sql, loi = self.cau_lenh_dau_tien(lambda: self.lap("GH1"))
        self.assertLaCauKhoaGhi(sql)
        self.assertIsInstance(loi, services.HoaDonDaTonTaiError)
        self.assertEqual(loi.hoa_don, hd)

        def trong_transaction_ben_goi():
            with transaction.atomic():
                return self.lap("GH2")

        sql, hd2 = self.cau_lenh_dau_tien(trong_transaction_ben_goi)
        self.assertLaCauKhoaGhi(sql)
        self.assertIsInstance(hd2, HoaDon)

    def test_lock_error_on_first_statement_is_retried(self):
        that = services._giu_khoa_ghi_sqlite

        def khoa_loi_mot_lan():
            hang_doi = [OperationalError("database is locked")]

            def side_effect():
                if hang_doi:
                    raise hang_doi.pop(0)
                return that()

            return mock.patch("apps.sales.services._giu_khoa_ghi_sqlite", side_effect=side_effect)

        with khoa_loi_mot_lan() as khoa:
            hd = self.lap("GH1")
        self.assertEqual(khoa.call_count, 2)
        self.assertRegex(hd.pk, r"^HD\d{8}0001$")
        # Kiểm tra trùng giỏ cũng nằm trong phạm vi thử lại: lỗi khóa không lọt ra ngoài.
        with khoa_loi_mot_lan() as khoa:
            with self.assertRaises(services.HoaDonDaTonTaiError) as ctx:
                self.lap("GH1")
        self.assertEqual(khoa.call_count, 2)
        self.assertEqual(ctx.exception.hoa_don, hd)
        self.assertEqual(self.cho.call_count, 2)
        self.assertEqual(HoaDon.objects.count(), 1)

    def test_business_errors_are_not_retried(self):
        with self.assertRaises(services.GiaoDichKhongHopLeError):
            services.lap_hoa_don(nguoi_lap=self.sales, ma_gio_hang="GH1", dong_hang=[DongHoaDon("S01", 101, 100000)])
        self.lap("GH1")
        with self.assertRaises(services.HoaDonDaTonTaiError):
            self.lap("GH1")
        self.cho.assert_not_called()
        self.assertEqual(HoaDon.objects.count(), 1)

    def test_recognises_real_sqlite_lock_errors_only(self):
        thu_muc = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, thu_muc, ignore_errors=True)
        duong_dan = os.path.join(thu_muc, "khoa.sqlite3")
        a = sqlite3.connect(duong_dan, isolation_level=None, timeout=0)
        b = sqlite3.connect(duong_dan, isolation_level=None, timeout=0)
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        # Tái hiện lỗi gốc: cả hai cùng đọc rồi cùng ghi -> không nâng được khóa.
        a.execute("BEGIN")
        b.execute("BEGIN")
        a.execute("SELECT count(*) FROM t").fetchall()
        b.execute("SELECT count(*) FROM t").fetchall()
        a.execute("INSERT INTO t VALUES (1)")

        def loi_django(sql):
            try:
                with DatabaseErrorWrapper(connection):
                    b.execute(sql)
            except OperationalError as error:
                return error
            self.fail(f"{sql!r} không gây OperationalError")

        loi_khoa = loi_django("INSERT INTO t VALUES (2)")
        self.assertIn("database is locked", str(loi_khoa))
        self.assertTrue(services._la_loi_khoa_tam_thoi(loi_khoa))
        self.assertFalse(services._la_loi_khoa_tam_thoi(loi_django("SELECT * FROM khong_ton_tai")))
        a.execute("ROLLBACK")
        b.execute("ROLLBACK")


@skipUnless(connection.vendor == "sqlite", "Kiểm thử khóa đặc thù SQLite")
class LapHoaDonDongThoiSQLiteTests(_DuLieuLapHoaDonMixin, TransactionTestCase):
    """Nhiều thu ngân lập hóa đơn cùng lúc trên một CSDL SQLite dạng file (luồng thật).

    CSDL test mặc định là SQLite in-memory dùng chung cache – cơ chế khóa khác file
    thật – nên dữ liệu được sao (backup API) sang một file tạm; mỗi luồng mở kết nối
    riêng tới file đó, đóng bằng ``connections.close_all()`` khi xong; file bị xóa sau test.
    """

    SO_LUONG = 6
    # Giờ cố định (sát nửa đêm) để mọi lần lập trong test cùng một ngày dù test chạy lúc nào.
    THOI_DIEM = THOI_DIEM_CO_DINH
    TIEN_TO = TIEN_TO_CO_DINH

    def setUp(self):
        # Ghim đồng hồ: ``timezone.localdate()`` (sinh mã) và ``timezone.now()`` (ngày lập,
        # nhật ký) đều đọc ``django.utils.timezone.now`` – patch ở mức module nên áp dụng cho mọi luồng.
        self.thoi_diem = timezone.make_aware(self.THOI_DIEM)
        patcher = _ghim_dong_ho(self.thoi_diem)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tao_du_lieu()
        thu_muc = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, thu_muc, ignore_errors=True)
        self.duong_dan = os.path.join(thu_muc, "dong_thoi.sqlite3")
        connection.ensure_connection()
        dich = sqlite3.connect(self.duong_dan)
        try:
            connection.connection.backup(dich)
        finally:
            dich.close()
        self.lop_ket_noi = type(connections["default"])
        self.cau_hinh = {**connections["default"].settings_dict, "NAME": self.duong_dan}

    def chay_song_song(self, cong_viec):
        """Chạy các hàm trong ``cong_viec`` đồng thời, mỗi hàm một luồng/kết nối tới file tạm."""
        rao = threading.Barrier(len(cong_viec))
        ket_qua = [None] * len(cong_viec)

        def chay(i, ham):
            connections["default"] = self.lop_ket_noi(dict(self.cau_hinh), "default")
            try:
                connections["default"].ensure_connection()
                rao.wait(timeout=30)
                ket_qua[i] = ham()
            except Exception as error:  # noqa: BLE001 – ghi lại để kiểm tra ở luồng chính
                ket_qua[i] = error
            finally:
                connections.close_all()
                del connections["default"]

        luong = [threading.Thread(target=chay, args=(i, ham)) for i, ham in enumerate(cong_viec)]
        for t in luong:
            t.start()
        for t in luong:
            t.join(timeout=60)
        self.assertFalse(any(t.is_alive() for t in luong), "Luồng lập hóa đơn bị treo")
        return ket_qua

    def tren_file(self, ham):
        return self.chay_song_song([ham])[0]

    def kiem_tra_lap_thanh_cong_het(self, ket_qua):
        loi = [r for r in ket_qua if isinstance(r, Exception)]
        self.assertEqual(loi, [])
        ma = sorted(hd.pk for hd in ket_qua)
        self.assertEqual(ma, [f"{self.TIEN_TO}{n:04d}" for n in range(1, self.SO_LUONG + 1)])
        self.assertTrue(all(hd.ngay_lap == self.thoi_diem for hd in ket_qua))

        def kiem_tra():
            return (
                HoaDon.objects.count(),
                ChiTietHoaDon.objects.count(),
                NhatKyThaoTac.objects.filter(hanh_dong="LAP_HOA_DON").count(),
                sorted(HoaDon.objects.values_list("pk", flat=True)),
            )

        self.assertEqual(self.tren_file(kiem_tra), (self.SO_LUONG, 2 * self.SO_LUONG, self.SO_LUONG, ma))

    def test_concurrent_invoices_for_different_carts_all_succeed(self):
        ket_qua = self.chay_song_song([lambda i=i: self.lap(f"GH{i}") for i in range(self.SO_LUONG)])
        self.kiem_tra_lap_thanh_cong_het(ket_qua)

    def test_concurrent_invoices_inside_caller_transactions_all_succeed(self):
        """Bên gọi tự mở ``transaction.atomic()`` và lập hóa đơn là thao tác CSDL đầu tiên.

        Đảm bảo (xem docstring ``lap_hoa_don``): chỉ một lần thử, nhưng câu đầu tiên
        vẫn là câu lấy khóa ghi nên các lần gọi chờ nhau theo busy timeout và đều
        thành công (không có lỗi nâng khóa, không ``HeThongDangBanError``).
        """

        def lap_trong_transaction_ben_goi(ma_gio_hang):
            with transaction.atomic():
                return self.lap(ma_gio_hang)

        ket_qua = self.chay_song_song(
            [lambda i=i: lap_trong_transaction_ben_goi(f"GH{i}") for i in range(self.SO_LUONG)]
        )
        self.kiem_tra_lap_thanh_cong_het(ket_qua)

    def test_concurrent_invoices_for_same_cart_create_exactly_one(self):
        ket_qua = self.chay_song_song([lambda: self.lap("GH-CHUNG") for _ in range(self.SO_LUONG)])
        thanh_cong = [r for r in ket_qua if isinstance(r, HoaDon)]
        trung = [r for r in ket_qua if isinstance(r, services.HoaDonDaTonTaiError)]
        self.assertEqual(len(thanh_cong), 1, ket_qua)
        self.assertEqual(len(trung), self.SO_LUONG - 1, ket_qua)
        self.assertTrue(all(e.hoa_don.pk == thanh_cong[0].pk for e in trung))
        self.assertEqual(
            self.tren_file(lambda: (HoaDon.objects.count(), ChiTietHoaDon.objects.count())), (1, 2)
        )
