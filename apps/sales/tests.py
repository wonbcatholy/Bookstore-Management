"""Tests hóa đơn (CN14, S8-T02) và thanh toán tích hợp tồn kho/điểm (CN16, S8-T04)."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.models import NhaXuatBan, Sach, TrangThaiKinhDoanh
from apps.common.models import NhatKyThaoTac
from apps.customers.models import KhachHang, LichSuDiem, TrangThaiKhachHang
from apps.inventory.models import TonKho
from apps.inventory.services import KhongDuTonError

from . import services
from .models import HoaDon, PhuongThucThanhToan, ThanhToan, TrangThaiChungTu, TrangThaiThanhToan
from .services import DongHoaDon

User = get_user_model()
PASSWORD = "Password@123"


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
        a = self.lap("GH1")
        b = self.lap("GH2", dong=[DongHoaDon("S01", 1, 100000)])
        self.assertEqual(int(b.pk[-4:]), int(a.pk[-4:]) + 1)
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
        self.assertContains(response, "Khách trả thiếu 55.000 ₫")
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
