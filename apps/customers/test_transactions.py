"""S9-T03 – Kiểm thử đồng thời khi lưu hồ sơ khách hàng (CN12, NFR-REL-02)."""

from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from apps.accounts.roles import SALES
from apps.common.sqlite_threads import SQLiteNhieuLuongMixin

from . import services
from .forms import KhachHangForm
from .models import KhachHang, TrangThaiKhachHang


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


class CapNhatHoSoDongThoiTests(TestCase):
    """Cập nhật hồ sơ khi dữ liệu khác thay đổi sau lúc tải bản ghi."""

    def setUp(self):
        user = get_user_model().objects.create_user(username="ban_hang", password="Password@123")
        user.groups.add(Group.objects.get(name=SALES))
        self.client.force_login(user)

    def _gui_cap_nhat_sau_chen(self, khach, data, chen_sau_khi_tinh_hop_le, *, query=""):
        kiem_tra_goc = KhachHangForm.is_valid

        def kiem_tra_roi_chen(form):
            hop_le = kiem_tra_goc(form)
            if hop_le:
                chen_sau_khi_tinh_hop_le()
            return hop_le

        url = f"{reverse('customers:update', args=[khach.pk])}{query}"
        with mock.patch.object(KhachHangForm, "is_valid", kiem_tra_roi_chen):
            return self.client.post(url, data)

    def test_update_preserves_concurrent_points_change(self):
        khach = KhachHang.objects.create(
            ho_ten="Nguyễn Văn A",
            so_dien_thoai="0901111111",
            email="a@example.com",
        )
        services.cong_diem_ban_hang(
            ma_khach_hang=khach.pk,
            ma_hoa_don="HD_TRUOC",
            gia_tri_thanh_toan=100_000,
            so_tien_moi_diem=10_000,
        )

        def thanh_toan_cong_diem():
            services.cong_diem_ban_hang(
                ma_khach_hang=khach.pk,
                ma_hoa_don="HD_CHEN",
                gia_tri_thanh_toan=150_000,
                so_tien_moi_diem=10_000,
            )

        response = self._gui_cap_nhat_sau_chen(
            khach,
            {
                "ho_ten": "Nguyễn Văn A Mới",
                "so_dien_thoai": "0901111111",
                "email": "moi@example.com",
            },
            thanh_toan_cong_diem,
        )

        self.assertRedirects(response, reverse("customers:detail", args=[khach.pk]))
        khach.refresh_from_db()
        self.assertEqual(khach.ho_ten, "Nguyễn Văn A Mới")
        self.assertEqual(khach.so_dien_thoai, "0901111111")
        self.assertEqual(khach.email, "moi@example.com")
        self.assertEqual(khach.diem_hien_tai, 25)

    def test_update_preserves_concurrent_deactivation_and_reason(self):
        khach = KhachHang.objects.create(ho_ten="Khách B", so_dien_thoai="0902222222")

        response = self._gui_cap_nhat_sau_chen(
            khach,
            {"ho_ten": "Khách B Mới", "so_dien_thoai": "0902222222", "email": ""},
            lambda: services.ngung_hoat_dong_khach_hang(khach.pk, "Khách yêu cầu ngừng"),
        )

        self.assertRedirects(response, reverse("customers:detail", args=[khach.pk]))
        khach.refresh_from_db()
        self.assertEqual(khach.ho_ten, "Khách B Mới")
        self.assertEqual(khach.trang_thai, TrangThaiKhachHang.NGUNG_HOAT_DONG)
        self.assertEqual(khach.ly_do_ngung_hoat_dong, "Khách yêu cầu ngừng")

    def test_update_preserves_concurrent_reactivation(self):
        khach = KhachHang.objects.create(
            ho_ten="Khách C",
            so_dien_thoai="0903333333",
            trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG,
            ly_do_ngung_hoat_dong="Tạm khóa",
        )

        response = self._gui_cap_nhat_sau_chen(
            khach,
            {"ho_ten": "Khách C Mới", "so_dien_thoai": "0903333333", "email": "c@example.com"},
            lambda: services.kich_hoat_lai_khach_hang(khach.pk),
        )

        self.assertRedirects(response, reverse("customers:detail", args=[khach.pk]))
        khach.refresh_from_db()
        self.assertEqual(khach.ho_ten, "Khách C Mới")
        self.assertEqual(khach.email, "c@example.com")
        self.assertEqual(khach.trang_thai, TrangThaiKhachHang.DANG_HOAT_DONG)
        self.assertIsNone(khach.ly_do_ngung_hoat_dong)

    def test_update_does_not_recreate_concurrently_deleted_customer(self):
        khach = KhachHang.objects.create(
            ho_ten="Khách Sẽ Xóa",
            so_dien_thoai="0904444444",
            email="xoa@example.com",
        )
        payload = {"ho_ten": "Tên Mới", "so_dien_thoai": "0904444444", "email": ""}

        with override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"]):
            missing_response = self.client.post(
                reverse("customers:update", args=["KH9999"]),
                payload,
            )
            response = self._gui_cap_nhat_sau_chen(
                khach,
                payload,
                lambda: services.xoa_khach_hang(khach.pk),
            )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.status_code, missing_response.status_code)
        self.assertTemplateUsed(response, "404.html")
        self.assertContains(response, reverse("customers:list"), status_code=404)
        self.assertFalse(KhachHang.objects.filter(pk=khach.pk).exists())
        self.assertEqual(list(get_messages(response.wsgi_request)), [])

    def test_update_duplicate_phone_race_keeps_input_and_concurrent_points(self):
        khach = KhachHang.objects.create(
            ho_ten="Khách Gốc",
            so_dien_thoai="0907777777",
        )
        services.cong_diem_ban_hang(
            ma_khach_hang=khach.pk,
            ma_hoa_don="HD_DUP_1",
            gia_tri_thanh_toan=100_000,
            so_tien_moi_diem=10_000,
        )

        def chen_diem_va_trung_sdt():
            services.cong_diem_ban_hang(
                ma_khach_hang=khach.pk,
                ma_hoa_don="HD_DUP_2",
                gia_tri_thanh_toan=150_000,
                so_tien_moi_diem=10_000,
            )
            KhachHang.objects.create(ho_ten="Người Chèn", so_dien_thoai="0908888888")

        response = self._gui_cap_nhat_sau_chen(
            khach,
            {
                "ho_ten": "Tên Đã Nhập",
                "so_dien_thoai": "0908888888",
                "email": "kept@example.com",
            },
            chen_diem_va_trung_sdt,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("so_dien_thoai", response.context["form"].errors)
        self.assertContains(response, 'value="Tên Đã Nhập"')
        self.assertContains(response, 'value="0908888888"')
        self.assertContains(response, 'value="kept@example.com"')
        khach.refresh_from_db()
        self.assertEqual(khach.ho_ten, "Khách Gốc")
        self.assertEqual(khach.so_dien_thoai, "0907777777")
        self.assertEqual(khach.diem_hien_tai, 25)

    def test_update_without_field_changes_and_with_context_still_succeeds(self):
        khach = KhachHang.objects.create(
            ho_ten="Khách Giữ Nguyên",
            so_dien_thoai="0905555555",
            email="keep@example.com",
        )
        query = "?q=keep&trang_thai=DANG_HOAT_DONG&list_page=2"
        response = self.client.post(
            f"{reverse('customers:update', args=[khach.pk])}{query}",
            {"ho_ten": "Khách Giữ Nguyên", "so_dien_thoai": "0905555555", "email": "keep@example.com"},
        )
        self.assertRedirects(
            response,
            f"{reverse('customers:detail', args=[khach.pk])}{query}",
        )
        msgs = list(get_messages(response.wsgi_request))
        self.assertEqual(
            [m.message for m in msgs],
            [f"Đã cập nhật thông tin khách hàng {khach.ma_khach_hang}."],
        )
