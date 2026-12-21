"""S9-T03 – Kiểm thử dữ liệu và giao dịch của thanh toán (CN11, CN13, CN16).

NFR-REL-01 (toàn vẹn), NFR-REL-02 (đồng thời), NFR-REL-03 (chống xử lý lặp).
"""

from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from apps.accounts.roles import SALES
from apps.books.models import NhaXuatBan, Sach
from apps.common.models import NhatKyThaoTac
from apps.common.sqlite_threads import SQLiteNhieuLuongMixin
from apps.customers.models import KhachHang, LichSuDiem
from apps.inventory import import_services as nhap
from apps.inventory.models import NhaCungCap, TonKho
from apps.inventory.services import KhongDuTonError

from . import services
from .models import HoaDon, PhuongThucThanhToan, ThanhToan, TrangThaiThanhToan
from .services import DongHoaDon

PASSWORD = "Password@123"


class _DuLieuThanhToan:
    TON_BAN_DAU = 100

    def tao_du_lieu(self):
        nxb = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="NXB Test")
        for ma, isbn, ten, gia in (
            ("S01", "9780306406157", "Lập trình Python", 100000),
            ("S02", "9780131103627", "Cấu trúc dữ liệu", 55000),
        ):
            Sach.objects.create(
                ma_sach=ma, isbn=isbn, ten_sach=ten, nam_xuat_ban=2024,
                gia_ban_hien_hanh=gia, nha_xuat_ban=nxb,
            )
        TonKho.objects.update(so_luong_ton=self.TON_BAN_DAU)
        self.sales = get_user_model().objects.create_user(username="thu_ngan", password=PASSWORD)
        self.sales.groups.add(Group.objects.get(name=SALES))
        self.khach = KhachHang.objects.create(ho_ten="Nguyễn Văn A", so_dien_thoai="0901234567")

    def lap(self, ma_gio_hang="GH1", so_luong=2, co_khach=True):
        return services.lap_hoa_don(
            nguoi_lap=self.sales,
            ma_gio_hang=ma_gio_hang,
            dong_hang=[DongHoaDon("S01", so_luong, 100000)],
            ma_khach_hang=self.khach.pk if co_khach else None,
            tham_so_diem=10000,
        )

    def tra(self, ma_hoa_don, so_tien):
        return services.ghi_nhan_thanh_toan(
            ma_hoa_don=ma_hoa_don,
            nguoi_thuc_hien=self.sales,
            phuong_thuc=PhuongThucThanhToan.TIEN_MAT,
            so_tien_khach_tra=so_tien,
        )

    def trang_thai(self):
        """Ảnh chụp mọi dữ liệu mà một lần thanh toán được phép thay đổi."""
        return {
            "ton": dict(TonKho.objects.values_list("sach_id", "so_luong_ton")),
            "thanh_toan": ThanhToan.objects.count(),
            "da_tra": HoaDon.objects.filter(trang_thai_thanh_toan=TrangThaiThanhToan.PAID).count(),
            "diem": KhachHang.objects.get(pk=self.khach.pk).diem_hien_tai,
            "lich_su_diem": LichSuDiem.objects.count(),
            "nhat_ky": NhatKyThaoTac.objects.filter(hanh_dong="GHI_NHAN_THANH_TOAN").count(),
        }


class ThanhToanRollbackTests(_DuLieuThanhToan, TestCase):
    """NFR-REL-01: lỗi ở bất kỳ bước ghi nào thì không giữ thay đổi nào."""

    def setUp(self):
        self.tao_du_lieu()
        self.hoa_don = self.lap()

    def test_failure_at_each_write_step_keeps_nothing(self):
        truoc = self.trang_thai()
        cac_buoc = {
            "tru_ton": "apps.sales.services.ton_kho.tru_ton_kho",
            "tao_thanh_toan": "apps.sales.services.ThanhToan.objects.create",
            "luu_trang_thai_paid": "apps.sales.services.HoaDon.save",
            "cong_diem": "apps.sales.services.diem_services.cong_diem_ban_hang",
            "ghi_nhat_ky": "apps.sales.services.record_audit_log",
        }
        for buoc, muc_tieu in cac_buoc.items():
            with self.subTest(buoc=buoc):
                with mock.patch(muc_tieu, side_effect=DatabaseError(f"lỗi ở bước {buoc}")):
                    with self.assertRaises(DatabaseError):
                        self.tra(self.hoa_don.pk, 200000)
                self.assertEqual(self.trang_thai(), truoc)

    def test_view_reports_database_failure_without_claiming_success(self):
        """NFR-REL-05: thông báo chưa hoàn tất, không lộ chi tiết kỹ thuật."""
        truoc = self.trang_thai()
        self.client.force_login(self.sales)
        url = reverse("sales:invoice_payment", args=[self.hoa_don.pk])
        with mock.patch("apps.sales.services.record_audit_log", side_effect=DatabaseError("chi tiet noi bo")):
            with self.assertLogs("apps.sales.views", level="ERROR"):
                response = self.client.post(url, {"phuong_thuc": "TIEN_MAT", "so_tien_khach_tra": "200000"})
        self.assertContains(response, "Thanh toán chưa hoàn tất")
        self.assertNotContains(response, "chi tiet noi bo")
        self.assertEqual(self.trang_thai(), truoc)

    def test_resubmitted_payment_form_changes_nothing(self):
        """NFR-REL-03: gửi lại cùng biểu mẫu sau khi đã thành công."""
        self.client.force_login(self.sales)
        url = reverse("sales:invoice_payment", args=[self.hoa_don.pk])
        du_lieu = {"phuong_thuc": "TIEN_MAT", "so_tien_khach_tra": "200000"}
        self.assertEqual(self.client.post(url, du_lieu).status_code, 302)
        sau_lan_dau = self.trang_thai()
        response = self.client.post(url, du_lieu, follow=True)
        self.assertContains(response, "đã được thanh toán")
        self.assertEqual(self.trang_thai(), sau_lan_dau)


@skipUnless(connection.vendor == "sqlite", "Kiểm thử khóa đặc thù SQLite")
class ThanhToanDongThoiTests(_DuLieuThanhToan, SQLiteNhieuLuongMixin, TransactionTestCase):
    """NFR-REL-02/03: nhiều yêu cầu thanh toán cùng lúc trên SQLite dạng file."""

    SO_LUONG = 6
    TON_BAN_DAU = 10

    def setUp(self):
        self.tao_du_lieu()

    def thanh_toan_song_song(self, hoa_don_list):
        self.chuyen_sang_file()
        return self.chay_song_song([
            lambda hd=hd: self.tra(hd.pk, hd.tong_thanh_toan) for hd in hoa_don_list
        ])

    def test_same_invoice_is_paid_exactly_once(self):
        hoa_don = self.lap()
        ket_qua = self.thanh_toan_song_song([hoa_don] * self.SO_LUONG)

        thanh_cong = [r for r in ket_qua if isinstance(r, services.KetQuaThanhToan)]
        bi_tu_choi = [r for r in ket_qua if isinstance(r, services.HoaDonDaThanhToanError)]
        self.assertEqual((len(thanh_cong), len(bi_tu_choi)), (1, self.SO_LUONG - 1), ket_qua)
        self.assertEqual(
            self.tren_file(self.trang_thai),
            {"ton": {"S01": 8, "S02": 10}, "thanh_toan": 1, "da_tra": 1,
             "diem": 20, "lich_su_diem": 1, "nhat_ky": 1},
        )

    def test_competing_invoices_never_oversell(self):
        # 6 hóa đơn x 3 cuốn trên tồn 10: đúng 3 lần thành công, còn 1 cuốn.
        hoa_don_list = [self.lap(f"GH{i}", so_luong=3) for i in range(self.SO_LUONG)]
        ket_qua = self.thanh_toan_song_song(hoa_don_list)

        thanh_cong = [r for r in ket_qua if isinstance(r, services.KetQuaThanhToan)]
        het_ton = [r for r in ket_qua if isinstance(r, KhongDuTonError)]
        self.assertEqual((len(thanh_cong), len(het_ton)), (3, 3), ket_qua)
        sau = self.tren_file(self.trang_thai)
        self.assertEqual((sau["ton"]["S01"], sau["thanh_toan"], sau["da_tra"], sau["diem"]), (1, 3, 3, 90))

    def test_all_payments_succeed_when_stock_is_enough(self):
        hoa_don_list = [self.lap(f"GH{i}", so_luong=1) for i in range(self.SO_LUONG)]
        ket_qua = self.thanh_toan_song_song(hoa_don_list)

        self.assertEqual([r for r in ket_qua if isinstance(r, Exception)], [])
        sau = self.tren_file(self.trang_thai)
        # Cùng một khách hàng: điểm không bị ghi đè giữa các luồng.
        self.assertEqual(
            (sau["ton"]["S01"], sau["thanh_toan"], sau["diem"], sau["lich_su_diem"]), (4, 6, 60, 6)
        )

    def test_import_confirmation_and_payments_at_the_same_time(self):
        """Nhập và bán cùng một đầu sách: tồn cuối = tồn đầu + nhập − bán."""
        NhaCungCap.objects.create(
            ma_nha_cung_cap="NCC01", ten_nha_cung_cap="Công ty Fahasa",
            so_dien_thoai="0911111111", dia_chi="60 Lê Lợi", ma_so_thue="0301234567",
        )
        phieu = []
        for _ in range(3):
            ma = nhap.create_import_receipt(
                user=self.sales, ma_nha_cung_cap="NCC01",
                lines=[{"ma_sach": "S01", "so_luong": 4, "don_gia_nhap": 60000}],
            ).pk
            phieu.append((ma, nhap.compute_receipt_confirm_token(nhap.get_import_receipt(ma))))
        hoa_don_list = [self.lap(f"GH{i}", so_luong=2) for i in range(3)]
        self.chuyen_sang_file()
        ket_qua = self.chay_song_song(
            [lambda hd=hd: self.tra(hd.pk, hd.tong_thanh_toan) for hd in hoa_don_list]
            + [lambda p=p: nhap.confirm_import_receipt(p[0], user=self.sales, expected_token=p[1]) for p in phieu]
        )

        self.assertEqual([r for r in ket_qua if isinstance(r, Exception)], [])
        self.assertEqual(self.tren_file(self.trang_thai)["ton"]["S01"], 10 + 12 - 6)
