"""S9-T03 – Kiểm thử dữ liệu và giao dịch nhập kho (CN10, CN11).

NFR-REL-01 (toàn vẹn), NFR-REL-02 (đồng thời), NFR-REL-03 (chống xử lý lặp).
"""

from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection
from django.test import TestCase, TransactionTestCase

from apps.books.models import NhaXuatBan, Sach
from apps.common.models import NhatKyThaoTac
from apps.common.sqlite_threads import SQLiteNhieuLuongMixin

from . import import_services as nhap
from .models import NhaCungCap, PhieuNhap, TonKho, TrangThaiHopTac, TrangThaiPhieuNhap


class _DuLieuNhapKho:
    def tao_du_lieu(self):
        nxb = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB01", ten_nha_xuat_ban="NXB Test")
        for ma, isbn, ten in (
            ("S01", "9780306406157", "Lập trình Python"),
            ("S02", "9780131103627", "Cấu trúc dữ liệu"),
        ):
            Sach.objects.create(
                ma_sach=ma, isbn=isbn, ten_sach=ten, nam_xuat_ban=2024,
                gia_ban_hien_hanh=100000, nha_xuat_ban=nxb,
            )
        NhaCungCap.objects.create(
            ma_nha_cung_cap="NCC01", ten_nha_cung_cap="Công ty Fahasa",
            so_dien_thoai="0911111111", dia_chi="60 Lê Lợi", ma_so_thue="0301234567",
            trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC,
        )
        self.kho = get_user_model().objects.create_user(username="thu_kho", password="Password@123")

    def tao_phieu(self):
        """Phiếu nháp 5 x S01 + 3 x S02; trả về (mã phiếu, token xác nhận)."""
        phieu = nhap.create_import_receipt(
            user=self.kho,
            ma_nha_cung_cap="NCC01",
            lines=[
                {"ma_sach": "S01", "so_luong": 5, "don_gia_nhap": 60000},
                {"ma_sach": "S02", "so_luong": 3, "don_gia_nhap": 40000},
            ],
        )
        return phieu.pk, nhap.compute_receipt_confirm_token(nhap.get_import_receipt(phieu.pk))

    def xac_nhan(self, ma, token):
        return nhap.confirm_import_receipt(ma, user=self.kho, expected_token=token)

    def trang_thai(self):
        return {
            "ton": dict(TonKho.objects.values_list("sach_id", "so_luong_ton")),
            "da_xac_nhan": PhieuNhap.objects.filter(trang_thai=TrangThaiPhieuNhap.DA_XAC_NHAN).count(),
            "da_ap_dung": PhieuNhap.objects.filter(da_ap_dung_ton_kho=True).count(),
            "nhat_ky": NhatKyThaoTac.objects.filter(hanh_dong=nhap.AUDIT_ACTION_CONFIRM).count(),
        }


class NhapKhoRollbackTests(_DuLieuNhapKho, TestCase):
    def setUp(self):
        self.tao_du_lieu()

    def test_failure_at_each_write_step_keeps_nothing(self):
        ma, token = self.tao_phieu()
        truoc = self.trang_thai()
        cac_buoc = {
            "luu_phieu": "apps.inventory.import_services.PhieuNhap.save",
            "cong_ton": "apps.inventory.services.cong_ton_kho",
            "ghi_nhat_ky": "apps.inventory.import_services.record_audit_log",
        }
        for buoc, muc_tieu in cac_buoc.items():
            with self.subTest(buoc=buoc):
                with mock.patch(muc_tieu, side_effect=DatabaseError(f"lỗi ở bước {buoc}")):
                    with self.assertRaises(nhap.ImportReceiptConfirmFailedError):
                        self.xac_nhan(ma, token)
                self.assertEqual(self.trang_thai(), truoc)


@skipUnless(connection.vendor == "sqlite", "Kiểm thử khóa đặc thù SQLite")
class NhapKhoDongThoiTests(_DuLieuNhapKho, SQLiteNhieuLuongMixin, TransactionTestCase):
    SO_LUONG = 6

    def setUp(self):
        self.tao_du_lieu()

    def test_same_receipt_adds_stock_exactly_once(self):
        ma, token = self.tao_phieu()
        self.chuyen_sang_file()
        ket_qua = self.chay_song_song([lambda: self.xac_nhan(ma, token) for _ in range(self.SO_LUONG)])

        thanh_cong = [r for r in ket_qua if isinstance(r, PhieuNhap)]
        lap = [r for r in ket_qua if isinstance(r, nhap.ImportReceiptAlreadyConfirmedError)]
        self.assertEqual((len(thanh_cong), len(lap)), (1, self.SO_LUONG - 1), ket_qua)
        self.assertEqual(
            self.tren_file(self.trang_thai),
            {"ton": {"S01": 5, "S02": 3}, "da_xac_nhan": 1, "da_ap_dung": 1, "nhat_ky": 1},
        )

    def test_receipts_sharing_books_all_add_their_quantity(self):
        phieu = [self.tao_phieu() for _ in range(self.SO_LUONG)]
        self.chuyen_sang_file()
        ket_qua = self.chay_song_song([lambda p=p: self.xac_nhan(*p) for p in phieu])

        self.assertEqual([r for r in ket_qua if isinstance(r, Exception)], [])
        self.assertEqual(
            self.tren_file(self.trang_thai),
            {"ton": {"S01": 30, "S02": 18}, "da_xac_nhan": 6, "da_ap_dung": 6, "nhat_ky": 6},
        )

    def test_concurrent_draft_creation_gets_distinct_codes(self):
        self.chuyen_sang_file()
        ket_qua = self.chay_song_song([lambda: self.tao_phieu()[0] for _ in range(self.SO_LUONG)])

        self.assertEqual([r for r in ket_qua if isinstance(r, Exception)], [])
        self.assertEqual(len(set(ket_qua)), self.SO_LUONG)

    def test_confirm_and_cancel_race_has_one_winner(self):
        ma, token = self.tao_phieu()
        self.chuyen_sang_file()
        ket_qua = self.chay_song_song([
            lambda: self.xac_nhan(ma, token),
            lambda: nhap.cancel_import_receipt(ma, reason="Nhập nhầm", user=self.kho),
        ])

        thang = [r for r in ket_qua if isinstance(r, PhieuNhap)]
        self.assertEqual(len(thang), 1, ket_qua)
        thua = next(r for r in ket_qua if r is not thang[0])
        self.assertIsInstance(thua, nhap.ImportReceiptServiceError)
        sau = self.tren_file(self.trang_thai)
        if thang[0].trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN:
            self.assertEqual(sau["ton"], {"S01": 5, "S02": 3})
        else:
            self.assertEqual(sau["ton"], {"S01": 0, "S02": 0})

    def test_concurrent_edits_of_one_draft_keep_exactly_one(self):
        ma, _ = self.tao_phieu()
        token = nhap.compute_receipt_version_token(nhap.get_import_receipt(ma))
        self.chuyen_sang_file()
        ket_qua = self.chay_song_song([
            lambda i=i: nhap.update_import_receipt(
                ma, user=self.kho, ma_nha_cung_cap="NCC01", expected_token=token,
                lines=[{"ma_sach": "S01", "so_luong": i + 1, "don_gia_nhap": 60000}],
            )
            for i in range(self.SO_LUONG)
        ])

        thanh_cong = [r for r in ket_qua if isinstance(r, PhieuNhap)]
        cu = [r for r in ket_qua if isinstance(r, nhap.ImportReceiptStaleError)]
        self.assertEqual((len(thanh_cong), len(cu)), (1, self.SO_LUONG - 1), ket_qua)
