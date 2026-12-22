"""S9-T03 – Kiểm thử đồng thời khi lưu hồ sơ khách hàng (CN12, NFR-REL-02)."""

from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from apps.accounts.roles import SALES
from apps.common.sqlite_threads import SQLiteNhieuLuongMixin

from .forms import KhachHangForm
from .models import KhachHang


@skipUnless(connection.vendor == "sqlite", "Kiểm thử khóa ghi của SQLite")
class ThemKhachHangDongThoiTests(SQLiteNhieuLuongMixin, TransactionTestCase):
    def test_concurrent_creation_gets_distinct_codes(self):
        self.chuyen_sang_file()

        def them(i):
            return lambda: KhachHang.objects.create(
                ho_ten=f"Khách {i}", so_dien_thoai=f"09100000{i:02d}"
            ).ma_khach_hang

        for dot in range(3):
            ket_qua = self.chay_song_song([them(dot * 10 + i) for i in range(8)])
            self.assertEqual([r for r in ket_qua if isinstance(r, Exception)], [])

        ma = self.tren_file(lambda: list(KhachHang.objects.values_list("ma_khach_hang", flat=True)))
        self.assertEqual(sorted(ma), [f"KH{i:04d}" for i in range(1, 25)])


class TrungSoDienThoaiKhiLuuTests(TestCase):
    """Người khác lưu cùng số điện thoại sau khi biểu mẫu đã kiểm tra trùng xong."""

    SDT = "0901234567"

    def setUp(self):
        user = get_user_model().objects.create_user(username="thu_ngan", password="Password@123")
        user.groups.add(Group.objects.get(name=SALES))
        self.client.force_login(user)

    def _gui_khi_bi_chen_truoc(self, url):
        kiem_tra_goc = KhachHangForm.is_valid

        def kiem_tra_roi_bi_chen(form):
            hop_le = kiem_tra_goc(form)
            if hop_le and not KhachHang.objects.filter(so_dien_thoai=self.SDT).exists():
                KhachHang.objects.create(ho_ten="Người đến trước", so_dien_thoai=self.SDT)
            return hop_le

        with mock.patch.object(KhachHangForm, "is_valid", kiem_tra_roi_bi_chen):
            return self.client.post(url, {"ho_ten": "Người đến sau", "so_dien_thoai": self.SDT, "email": ""})

    def test_create_reports_duplicate_phone(self):
        response = self._gui_khi_bi_chen_truoc(reverse("customers:create"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("so_dien_thoai", response.context["form"].errors)
        self.assertEqual(list(KhachHang.objects.values_list("ho_ten", flat=True)), ["Người đến trước"])

    def test_update_reports_duplicate_phone(self):
        khach = KhachHang.objects.create(ho_ten="Khách cũ", so_dien_thoai="0907654321")

        response = self._gui_khi_bi_chen_truoc(reverse("customers:update", args=[khach.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertIn("so_dien_thoai", response.context["form"].errors)
        khach.refresh_from_db()
        self.assertEqual((khach.ho_ten, khach.so_dien_thoai), ("Khách cũ", "0907654321"))
