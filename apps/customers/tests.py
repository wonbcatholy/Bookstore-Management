"""Tests phân hệ khách hàng (CN12) và điểm thân thiết (CN13)."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from apps.accounts.roles import ADMIN, INVENTORY, SALES

from . import services
from .forms import KhachHangForm
from .models import (
    KhachHang,
    LichSuDiem,
    LoaiPhatSinhDiem,
    NguonPhatSinhDiem,
    TrangThaiKhachHang,
)

User = get_user_model()


def _user(username, *roles):
    user = User.objects.create_user(username=username, password="Password@123")
    for role in roles:
        user.groups.add(Group.objects.get(name=role))
    return user


class KhachHangModelTests(TestCase):
    def test_auto_generates_sequential_code(self):
        kh1 = KhachHang.objects.create(ho_ten="Khách A", so_dien_thoai="0901000001")
        kh2 = KhachHang.objects.create(ho_ten="Khách B", so_dien_thoai="0901000002")
        self.assertEqual(kh1.ma_khach_hang, "KH0001")
        self.assertEqual(kh2.ma_khach_hang, "KH0002")

    def test_code_continues_after_highest_existing(self):
        KhachHang.objects.create(ma_khach_hang="KH0010", ho_ten="Cũ", so_dien_thoai="0901000010")
        kh = KhachHang.objects.create(ho_ten="Mới", so_dien_thoai="0901000011")
        self.assertEqual(kh.ma_khach_hang, "KH0011")

    def test_defaults_active_and_zero_points(self):
        kh = KhachHang.objects.create(ho_ten="Khách", so_dien_thoai="0901000003")
        self.assertEqual(kh.trang_thai, TrangThaiKhachHang.DANG_HOAT_DONG)
        self.assertEqual(kh.diem_hien_tai, 0)
        self.assertTrue(kh.dang_hoat_dong)

    def test_duplicate_phone_rejected_by_database(self):
        KhachHang.objects.create(ho_ten="A", so_dien_thoai="0901000004")
        kh = KhachHang(ho_ten="B", so_dien_thoai="0901000004")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                kh.save()
        self.assertEqual(kh.ma_khach_hang, "")

    def test_invalid_phone_format(self):
        for sdt in ("123456789", "1901234567", "09012345678x", "090123"):
            with self.subTest(sdt=sdt):
                kh = KhachHang(ma_khach_hang="KH9999", ho_ten="X", so_dien_thoai=sdt)
                with self.assertRaises(ValidationError):
                    kh.full_clean()

    def test_invalid_status_rejected_by_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                KhachHang.objects.create(
                    ho_ten="X", so_dien_thoai="0901000005", trang_thai="SAI"
                )

    def test_seed_command_is_idempotent(self):
        call_command("seed_customers", stdout=StringIO())
        call_command("seed_customers", stdout=StringIO())
        self.assertEqual(KhachHang.objects.count(), 5)


class KhachHangFormTests(TestCase):
    def test_form_has_no_points_or_status_field(self):
        form = KhachHangForm()
        self.assertEqual(list(form.fields), ["ho_ten", "so_dien_thoai", "email"])

    def test_normalizes_phone_and_name(self):
        form = KhachHangForm(
            data={"ho_ten": "  Nguyễn   Văn  An ", "so_dien_thoai": "090 123.45-67", "email": ""}
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["ho_ten"], "Nguyễn Văn An")
        self.assertEqual(form.cleaned_data["so_dien_thoai"], "0901234567")
        self.assertIsNone(form.cleaned_data["email"])

    def test_duplicate_inactive_profile_suggests_reactivation(self):
        KhachHang.objects.create(
            ho_ten="Cũ",
            so_dien_thoai="0901234567",
            trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG,
        )
        form = KhachHangForm(data={"ho_ten": "Mới", "so_dien_thoai": "0901234567"})
        self.assertFalse(form.is_valid())
        self.assertIn("kích hoạt lại", form.errors["so_dien_thoai"][0])

    def test_editing_keeps_own_phone(self):
        kh = KhachHang.objects.create(ho_ten="A", so_dien_thoai="0901234567")
        form = KhachHangForm(
            data={"ho_ten": "A mới", "so_dien_thoai": "0901234567"}, instance=kh
        )
        self.assertTrue(form.is_valid(), form.errors)


class KhachHangViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = _user("admin_kh", ADMIN)
        cls.sales = _user("sales_kh", SALES)
        cls.inventory = _user("inv_kh", INVENTORY)
        cls.lan = KhachHang.objects.create(
            ho_ten="Nguyễn Thị Lan", so_dien_thoai="0901234567", email="lan@example.com"
        )
        cls.minh = KhachHang.objects.create(ho_ten="Trần Văn Minh", so_dien_thoai="0912345678")
        cls.bao = KhachHang.objects.create(
            ho_ten="Võ Quốc Bảo",
            so_dien_thoai="0977889900",
            trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG,
        )

    def _codes(self, response):
        return [kh.ma_khach_hang for kh in response.context["customers"]]

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(reverse("customers:list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_inventory_staff_forbidden(self):
        self.client.force_login(self.inventory)
        urls = [
            reverse("customers:list"),
            reverse("customers:create"),
            reverse("customers:detail", args=[self.lan.pk]),
            reverse("customers:update", args=[self.lan.pk]),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_admin_and_sales_can_view_list(self):
        for user in (self.admin, self.sales):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(reverse("customers:list"))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "customers/customer_list.html")
                self.assertEqual(len(self._codes(response)), 3)

    def test_search_by_name_phone_email(self):
        self.client.force_login(self.sales)
        cases = {"lan": [self.lan.pk], "0912": [self.minh.pk], "lan@example": [self.lan.pk]}
        for keyword, expected in cases.items():
            with self.subTest(keyword=keyword):
                response = self.client.get(reverse("customers:list"), {"q": keyword})
                self.assertEqual(self._codes(response), expected)

    def test_search_name_ignores_case_and_vietnamese_marks(self):
        self.client.force_login(self.sales)
        cases = {
            "nguyễn thị": [self.lan.pk],
            "TRẦN": [self.minh.pk],
            "võ quốc bảo": [self.bao.pk],
            "vo quoc": [self.bao.pk],
        }
        for keyword, expected in cases.items():
            with self.subTest(keyword=keyword):
                response = self.client.get(reverse("customers:list"), {"q": keyword})
                self.assertEqual(self._codes(response), expected)

    def test_filter_by_status_combined_with_keyword(self):
        self.client.force_login(self.sales)
        response = self.client.get(
            reverse("customers:list"), {"trang_thai": TrangThaiKhachHang.NGUNG_HOAT_DONG}
        )
        self.assertEqual(self._codes(response), [self.bao.pk])
        response = self.client.get(
            reverse("customers:list"),
            {"q": "Võ", "trang_thai": TrangThaiKhachHang.DANG_HOAT_DONG},
        )
        self.assertEqual(self._codes(response), [])

    def test_no_result_shows_message_and_creates_nothing(self):
        self.client.force_login(self.sales)
        response = self.client.get(reverse("customers:list"), {"q": "không-tồn-tại"})
        self.assertContains(response, "Không tìm thấy khách hàng phù hợp")
        self.assertEqual(KhachHang.objects.count(), 3)

    def test_create_customer(self):
        self.client.force_login(self.sales)
        response = self.client.post(
            reverse("customers:create"),
            {"ho_ten": "Phạm Thu Hà", "so_dien_thoai": "0933221100", "email": ""},
        )
        kh = KhachHang.objects.get(so_dien_thoai="0933221100")
        self.assertRedirects(response, reverse("customers:detail", args=[kh.pk]))
        self.assertEqual(kh.trang_thai, TrangThaiKhachHang.DANG_HOAT_DONG)
        self.assertEqual(kh.diem_hien_tai, 0)

    def test_create_with_duplicate_phone_is_blocked(self):
        self.client.force_login(self.sales)
        response = self.client.post(
            reverse("customers:create"),
            {"ho_ten": "Trùng", "so_dien_thoai": "0901234567"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["so_dien_thoai"])
        self.assertEqual(KhachHang.objects.count(), 3)

    def test_update_customer_does_not_touch_points(self):
        KhachHang.objects.filter(pk=self.lan.pk).update(diem_hien_tai=50)
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("customers:update", args=[self.lan.pk]),
            {
                "ho_ten": "Nguyễn Thị Lan Anh",
                "so_dien_thoai": "0901234567",
                "email": "lananh@example.com",
                "diem_hien_tai": 9999,
            },
        )
        self.assertRedirects(response, reverse("customers:detail", args=[self.lan.pk]))
        self.lan.refresh_from_db()
        self.assertEqual(self.lan.ho_ten, "Nguyễn Thị Lan Anh")
        self.assertEqual(self.lan.diem_hien_tai, 50)

    def test_detail_and_missing_customer(self):
        self.client.force_login(self.sales)
        response = self.client.get(reverse("customers:detail", args=[self.lan.pk]))
        self.assertContains(response, "Nguyễn Thị Lan")
        for name in ("customers:detail", "customers:update"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name, args=["KH9999"]))
                self.assertEqual(response.status_code, 404)

    def test_sidebar_links_to_customer_module(self):
        self.client.force_login(self.sales)
        response = self.client.get(reverse("customers:list"))
        items = [i for s in response.context["nav_sections"] for i in s["items"]]
        customers = next(i for i in items if i["slug"] == "customers")
        self.assertEqual(customers["url"], reverse("customers:list"))
        self.assertTrue(customers["is_active"])
        self.assertFalse(customers["is_placeholder"])


class DiemServiceTests(TestCase):
    """CN13: ghi nhận điểm nguyên tử, chống trùng, theo trạng thái khách hàng."""

    def setUp(self):
        self.kh = KhachHang.objects.create(ho_ten="Khách điểm", so_dien_thoai="0905000001")

    def _diem(self):
        self.kh.refresh_from_db()
        return self.kh.diem_hien_tai

    def test_tinh_diem_rounds_down_and_caps(self):
        self.assertEqual(services.tinh_diem(259_000, 10_000), 25)
        self.assertEqual(services.tinh_diem(9_999, 10_000), 0)
        self.assertEqual(services.tinh_diem(1_000_000, 10_000, toi_da_moi_don=50), 50)
        with self.assertRaises(services.DiemKhongHopLeError):
            services.tinh_diem(100_000, 0)

    def test_cong_diem_ban_hang_records_history(self):
        ket_qua = services.cong_diem_ban_hang(
            ma_khach_hang=self.kh.pk, ma_hoa_don="HD01", gia_tri_thanh_toan=250_000, so_tien_moi_diem=10_000
        )
        self.assertTrue(ket_qua.da_ghi_moi)
        ls = ket_qua.lich_su
        self.assertEqual((ls.diem_truoc, ls.so_diem_thay_doi, ls.diem_sau), (0, 25, 25))
        self.assertEqual(ls.loai_phat_sinh, LoaiPhatSinhDiem.CONG)
        self.assertEqual(ls.ma_nguon_phat_sinh, "HD01")
        self.assertEqual(ls.tham_so_diem_ap_dung, 10_000)
        self.assertEqual(self._diem(), 25)

    def test_same_invoice_is_not_counted_twice(self):
        kwargs = dict(ma_khach_hang=self.kh.pk, ma_hoa_don="HD02", gia_tri_thanh_toan=100_000, so_tien_moi_diem=10_000)
        services.cong_diem_ban_hang(**kwargs)
        lan_hai = services.cong_diem_ban_hang(**kwargs)
        self.assertFalse(lan_hai.da_ghi_moi)
        self.assertEqual(self._diem(), 10)
        self.assertEqual(LichSuDiem.objects.count(), 1)

    def test_zero_points_creates_no_entry(self):
        self.assertIsNone(
            services.cong_diem_ban_hang(
                ma_khach_hang=self.kh.pk, ma_hoa_don="HD03", gia_tri_thanh_toan=5_000, so_tien_moi_diem=10_000
            )
        )
        self.assertEqual(LichSuDiem.objects.count(), 0)

    def test_inactive_customer_gets_no_new_points_but_can_be_deducted(self):
        services.cong_diem_ban_hang(
            ma_khach_hang=self.kh.pk, ma_hoa_don="HD04", gia_tri_thanh_toan=100_000, so_tien_moi_diem=10_000
        )
        services.ngung_hoat_dong_khach_hang(self.kh.pk, "Khách yêu cầu")
        with self.assertRaises(services.KhachHangKhongHopLeError):
            services.cong_diem_ban_hang(
                ma_khach_hang=self.kh.pk, ma_hoa_don="HD05", gia_tri_thanh_toan=100_000, so_tien_moi_diem=10_000
            )
        services.tru_diem_huy_hoan_tra(
            ma_khach_hang=self.kh.pk, ma_yeu_cau="YC01", so_diem_tru=4, tham_so_diem_ap_dung=10_000
        )
        self.assertEqual(self._diem(), 6)

    def test_deduction_cannot_make_balance_negative(self):
        with self.assertRaises(services.DiemKhongHopLeError):
            services.tru_diem_huy_hoan_tra(
                ma_khach_hang=self.kh.pk, ma_yeu_cau="YC02", so_diem_tru=1, tham_so_diem_ap_dung=10_000
            )
        self.assertEqual(LichSuDiem.objects.count(), 0)
        self.assertEqual(self._diem(), 0)

    def test_invalid_inputs_rejected(self):
        base = dict(
            ma_khach_hang=self.kh.pk,
            nguon_phat_sinh=NguonPhatSinhDiem.HOA_DON,
            ma_nguon_phat_sinh="HD09",
            ma_khoa_chong_trung="K09",
            tham_so_diem_ap_dung=10_000,
        )
        cases = [
            dict(so_diem_thay_doi=0, loai_phat_sinh=LoaiPhatSinhDiem.CONG),
            dict(so_diem_thay_doi=-5, loai_phat_sinh=LoaiPhatSinhDiem.CONG),
            dict(so_diem_thay_doi=5, loai_phat_sinh=LoaiPhatSinhDiem.TRU),
            dict(so_diem_thay_doi=5, loai_phat_sinh="SAI"),
        ]
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(services.DiemKhongHopLeError):
                    services.ghi_nhan_diem(**base, **case)
        with self.assertRaises(services.KhachHangKhongHopLeError):
            services.ghi_nhan_diem(**{**base, "ma_khach_hang": "KH9999"}, so_diem_thay_doi=5,
                                   loai_phat_sinh=LoaiPhatSinhDiem.CONG)

    def test_rollback_inside_outer_transaction(self):
        """Lỗi của giao dịch nguồn (vd. thanh toán thất bại) phải hoàn tác cả điểm."""
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                services.cong_diem_ban_hang(
                    ma_khach_hang=self.kh.pk, ma_hoa_don="HD06", gia_tri_thanh_toan=100_000, so_tien_moi_diem=10_000
                )
                raise RuntimeError("thanh toán thất bại")
        self.assertEqual(self._diem(), 0)
        self.assertEqual(LichSuDiem.objects.count(), 0)

    def test_database_enforces_point_formula(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                LichSuDiem.objects.create(
                    khach_hang=self.kh, so_diem_thay_doi=5, loai_phat_sinh=LoaiPhatSinhDiem.CONG,
                    nguon_phat_sinh=NguonPhatSinhDiem.HOA_DON, ma_nguon_phat_sinh="HD07",
                    diem_truoc=0, diem_sau=6, ma_khoa_chong_trung="K07", tham_so_diem_ap_dung=1,
                )


class TrangThaiHoSoServiceTests(TestCase):
    def setUp(self):
        self.kh = KhachHang.objects.create(ho_ten="Khách", so_dien_thoai="0905000002")

    def test_deactivate_requires_reason_and_rejects_twice(self):
        with self.assertRaises(services.DiemKhongHopLeError):
            services.ngung_hoat_dong_khach_hang(self.kh.pk, "   ")
        services.ngung_hoat_dong_khach_hang(self.kh.pk, " Chuyển  đi ")
        self.kh.refresh_from_db()
        self.assertEqual(self.kh.trang_thai, TrangThaiKhachHang.NGUNG_HOAT_DONG)
        self.assertEqual(self.kh.ly_do_ngung_hoat_dong, "Chuyển đi")
        with self.assertRaises(services.TrangThaiKhongPhuHopError):
            services.ngung_hoat_dong_khach_hang(self.kh.pk, "Lần hai")

    def test_reactivate_clears_reason(self):
        services.ngung_hoat_dong_khach_hang(self.kh.pk, "Lý do")
        services.kich_hoat_lai_khach_hang(self.kh.pk)
        self.kh.refresh_from_db()
        self.assertTrue(self.kh.dang_hoat_dong)
        self.assertIsNone(self.kh.ly_do_ngung_hoat_dong)
        with self.assertRaises(services.TrangThaiKhongPhuHopError):
            services.kich_hoat_lai_khach_hang(self.kh.pk)

    def test_delete_blocked_when_referenced_and_not_auto_deactivated(self):
        services.cong_diem_ban_hang(
            ma_khach_hang=self.kh.pk, ma_hoa_don="HD10", gia_tri_thanh_toan=50_000, so_tien_moi_diem=10_000
        )
        with self.assertRaises(services.KhongTheXoaKhachHangError):
            services.xoa_khach_hang(self.kh.pk)
        self.kh.refresh_from_db()
        self.assertTrue(self.kh.dang_hoat_dong)

    def test_delete_customer_without_history(self):
        services.xoa_khach_hang(self.kh.pk)
        self.assertFalse(KhachHang.objects.filter(pk=self.kh.pk).exists())


class AdminActionViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = _user("admin_act", ADMIN)
        cls.sales = _user("sales_act", SALES)

    def setUp(self):
        self.kh = KhachHang.objects.create(ho_ten="Khách thao tác", so_dien_thoai="0905000003")

    def test_sales_cannot_use_admin_actions(self):
        self.client.force_login(self.sales)
        for name in ("customers:deactivate", "customers:reactivate", "customers:delete"):
            with self.subTest(name=name):
                url = reverse(name, args=[self.kh.pk])
                self.assertEqual(self.client.post(url, {"ly_do": "x"}).status_code, 403)
        detail = self.client.get(reverse("customers:detail", args=[self.kh.pk]))
        self.assertNotContains(detail, "Ngừng hoạt động</a>")
        self.assertNotContains(detail, "Lịch sử mua hàng")

    def test_admin_sees_actions_and_purchase_history_section(self):
        self.client.force_login(self.admin)
        detail = self.client.get(reverse("customers:detail", args=[self.kh.pk]))
        self.assertContains(detail, reverse("customers:deactivate", args=[self.kh.pk]))
        self.assertContains(detail, "Lịch sử mua hàng")

    def test_deactivate_flow(self):
        self.client.force_login(self.admin)
        url = reverse("customers:deactivate", args=[self.kh.pk])
        response = self.client.post(url, {"ly_do": ""})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["ly_do"])

        response = self.client.post(url, {"ly_do": "Khách yêu cầu"})
        self.assertRedirects(response, reverse("customers:detail", args=[self.kh.pk]))
        self.kh.refresh_from_db()
        self.assertFalse(self.kh.dang_hoat_dong)

        response = self.client.post(reverse("customers:reactivate", args=[self.kh.pk]))
        self.assertRedirects(response, reverse("customers:detail", args=[self.kh.pk]))
        self.kh.refresh_from_db()
        self.assertTrue(self.kh.dang_hoat_dong)

    def test_reactivate_requires_post(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("customers:reactivate", args=[self.kh.pk])).status_code, 405)

    def test_delete_confirmation_and_blocked_delete(self):
        self.client.force_login(self.admin)
        url = reverse("customers:delete", args=[self.kh.pk])
        self.assertContains(self.client.get(url), "Xác nhận xóa")

        services.cong_diem_ban_hang(
            ma_khach_hang=self.kh.pk, ma_hoa_don="HD11", gia_tri_thanh_toan=50_000, so_tien_moi_diem=10_000
        )
        response = self.client.post(url, follow=True)
        self.assertContains(response, "Không thể xóa")
        self.assertTrue(KhachHang.objects.filter(pk=self.kh.pk).exists())

    def test_delete_success(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("customers:delete", args=[self.kh.pk]))
        self.assertRedirects(response, reverse("customers:list"))
        self.assertFalse(KhachHang.objects.filter(pk=self.kh.pk).exists())


class LoyaltyViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sales = _user("sales_loy", SALES)
        cls.inventory = _user("inv_loy", INVENTORY)
        cls.a = KhachHang.objects.create(ho_ten="Ít điểm", so_dien_thoai="0905000004")
        cls.b = KhachHang.objects.create(ho_ten="Nhiều điểm", so_dien_thoai="0905000005")
        services.cong_diem_ban_hang(
            ma_khach_hang=cls.b.pk, ma_hoa_don="HD20", gia_tri_thanh_toan=300_000, so_tien_moi_diem=10_000
        )

    def test_loyalty_list_sorted_by_points(self):
        self.client.force_login(self.sales)
        response = self.client.get(reverse("customers:loyalty"))
        self.assertEqual([c.pk for c in response.context["customers"]], [self.b.pk, self.a.pk])

    def test_points_history_page(self):
        self.client.force_login(self.sales)
        response = self.client.get(reverse("customers:points", args=[self.b.pk]))
        self.assertContains(response, "HD20")
        self.assertContains(response, "+30")
        empty = self.client.get(reverse("customers:points", args=[self.a.pk]))
        self.assertContains(empty, "Chưa có lịch sử điểm")
        self.assertEqual(self.client.get(reverse("customers:points", args=["KH9999"])).status_code, 404)

    def test_inventory_staff_forbidden(self):
        self.client.force_login(self.inventory)
        self.assertEqual(self.client.get(reverse("customers:loyalty")).status_code, 403)
        self.assertEqual(self.client.get(reverse("customers:points", args=[self.a.pk])).status_code, 403)

    def test_only_most_specific_sidebar_item_is_active(self):
        self.client.force_login(self.sales)
        response = self.client.get(reverse("customers:loyalty"))
        active = [i["slug"] for s in response.context["nav_sections"] for i in s["items"] if i["is_active"]]
        self.assertEqual(active, ["loyalty"])

    def test_customers_loyalty_and_points_use_unified_pagination(self):
        self.client.force_login(self.sales)
        # Single page renders no pagination nav.
        for url in (
            reverse("customers:list"),
            reverse("customers:loyalty"),
            reverse("customers:points", args=[self.b.pk]),
        ):
            res = self.client.get(url)
            self.assertNotContains(res, '<nav class="pagination"')

        # Create 25 more customers so list & loyalty span 2 pages.
        for idx in range(1, 26):
            KhachHang.objects.create(
                ma_khach_hang=f"KH{idx + 100:04d}",
                ho_ten=f"Khách Phân Trang {idx:02d}",
                so_dien_thoai=f"0911000{idx:03d}",
                diem_hien_tai=idx,
            )

        for url_name in ("customers:list", "customers:loyalty"):
            res = self.client.get(reverse(url_name), {"q": "Khách Phân Trang"})
            self.assertEqual(res.status_code, 200)
            self.assertContains(res, '<nav class="pagination"')
            self.assertContains(res, 'pagination__item--current" aria-current="page">1</span>')
            self.assertContains(res, ">Sau</a>")
            self.assertContains(res, "q=Kh")
            self.assertContains(res, "page=2")

        # Create 22 point-history entries for customer b -> 2 pages.
        for idx in range(22):
            services.cong_diem_ban_hang(
                ma_khach_hang=self.b.pk,
                ma_hoa_don=f"HDPG{idx:02d}",
                gia_tri_thanh_toan=100_000,
                so_tien_moi_diem=10_000,
            )
        pts = self.client.get(reverse("customers:points", args=[self.b.pk]))
        self.assertEqual(pts.status_code, 200)
        self.assertContains(pts, '<nav class="pagination"')
        self.assertContains(pts, 'pagination__item--current" aria-current="page">1</span>')
        self.assertContains(pts, ">Sau</a>")

    def test_customers_loyalty_and_points_ui_redesign(self):
        import re

        solid_danger_re = re.compile(r'class="[^"]*\bbtn--danger\b(?!-outline)')
        inactive = KhachHang.objects.create(ho_ten="Khách Ngừng", so_dien_thoai="0905000099")
        services.ngung_hoat_dong_khach_hang(inactive.pk, "Khách yêu cầu")

        admin = _user("admin_ui_cust", ADMIN)
        self.client.force_login(admin)

        # Customer list: card, summary wording, primary cell, dot badges, filter clear behaviour.
        long_name = "Nguyễn Thị Thanh Huyền Minh Phương Thảo1"
        long_email = "nguyen.thi.thanh.huyen.minh@bookstore.vn"
        self.assertEqual(len(long_name), 40)
        self.assertEqual(len(long_email), 40)
        long_customer = KhachHang.objects.create(
            ho_ten=long_name,
            so_dien_thoai="0905000088",
            email=long_email,
        )

        list_url = reverse("customers:list")
        res = self.client.get(list_url)
        html = res.content.decode("utf-8")
        self.assertIn("list-filter-bar", html)
        self.assertIn("list-results-card", html)
        self.assertIn("list-table--cards", html)
        self.assertIn('role="table"', html)
        self.assertIn('data-label="SĐT"', html)
        self.assertIn('data-label="Email"', html)
        self.assertIn(long_name, html)
        self.assertIn(long_email, html)
        self.assertRegex(
            html,
            rf'<td[^>]*class="list-table__actions"[^>]*>[\s\S]*?<div class="list-table__action-group">[\s\S]*?{re.escape(reverse("customers:detail", args=[long_customer.pk]))}[\s\S]*?Xem[\s\S]*?{re.escape(reverse("customers:update", args=[long_customer.pk]))}[\s\S]*?Sửa[\s\S]*?</div>',
        )
        self.assertIn("Hiển thị <strong>1–4</strong> trong tổng số <strong>4</strong> khách hàng.", html)
        self.assertIn('<span class="badge badge--dot badge--success">Đang hoạt động</span>', html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng hoạt động</span>', html)
        self.assertNotIn("badge--status-active", html)
        self.assertNotIn("badge--danger", html)
        self.assertIsNone(solid_danger_re.search(html))
        self.assertNotIn("Xóa bộ lọc", html)
        self.assertNotContains(self.client.get(list_url, {"q": "   ", "trang_thai": ""}), "Xóa bộ lọc")
        filtered = self.client.get(list_url, {"q": "Nhiều điểm"})
        self.assertContains(filtered, "Xóa bộ lọc")
        self.assertContains(filtered, "Tìm thấy <strong>1</strong> khách hàng phù hợp (hiển thị 1–1).", html=True)
        self.assertContains(self.client.get(list_url, {"trang_thai": "BAD"}), "Xóa bộ lọc")

        # Loyalty list keeps descending points wording + book-list summary + dot badges.
        loy_html = self.client.get(reverse("customers:loyalty")).content.decode("utf-8")
        self.assertIn("list-results-card", loy_html)
        self.assertIn("list-table--cards", loy_html)
        self.assertIn("sắp xếp theo điểm giảm dần", loy_html)
        self.assertIn("Hiển thị <strong>1–4</strong> trong tổng số <strong>4</strong> khách hàng", loy_html)
        self.assertIn('<span class="badge badge--dot badge--success">Đang hoạt động</span>', loy_html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng hoạt động</span>', loy_html)
        self.assertIn('data-label="Điểm hiện tại"', loy_html)

        # Points history sits in card with summary, mobile labels, and non-breaking source transaction codes.
        hyphen_code = "HD-2026-000123"
        very_long_code = "HD-2026-" + ("9" * 56)
        services.cong_diem_ban_hang(
            ma_khach_hang=self.b.pk,
            ma_hoa_don=hyphen_code,
            gia_tri_thanh_toan=100_000,
            so_tien_moi_diem=10_000,
        )
        services.cong_diem_ban_hang(
            ma_khach_hang=self.b.pk,
            ma_hoa_don=very_long_code,
            gia_tri_thanh_toan=100_000,
            so_tien_moi_diem=10_000,
        )
        pts_html = self.client.get(reverse("customers:points", args=[self.b.pk])).content.decode("utf-8")
        self.assertIn("list-results-card", pts_html)
        self.assertIn("list-table--cards", pts_html)
        self.assertIn('data-label="Thời điểm"', pts_html)
        self.assertIn('data-label="Thay đổi"', pts_html)
        self.assertIn('data-label="Điểm sau"', pts_html)
        self.assertIn("Hiển thị <strong>1–3</strong> trong tổng số <strong>3</strong> lượt thay đổi điểm.", pts_html)
        for code in (hyphen_code, very_long_code):
            self.assertIn(
                f'<td role="cell" class="list-table__source list-table__stack" data-label="Nguồn">'
                f'Hóa đơn bán hàng: <span class="list-table__code list-table__code--source">{code}</span></td>',
                pts_html,
            )

        # Customer detail uses dot status badge, card table for recent points with intact source codes,
        # outlined delete button; delete confirm keeps solid red.
        detail_html = self.client.get(reverse("customers:detail", args=[self.b.pk])).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--success">Đang hoạt động</span>', detail_html)
        self.assertIn("list-table--cards", detail_html)
        for code in (hyphen_code, very_long_code):
            self.assertIn(
                f'<td role="cell" class="list-table__source list-table__stack" data-label="Nguồn">'
                f'Hóa đơn bán hàng <span class="list-table__code list-table__code--source">{code}</span></td>',
                detail_html,
            )
        self.assertIn("btn--danger-outline", detail_html)
        self.assertIsNone(solid_danger_re.search(detail_html))

        del_html = self.client.get(reverse("customers:delete", args=[inactive.pk])).content.decode("utf-8")
        self.assertIsNotNone(solid_danger_re.search(del_html))

    def test_customer_deactivate_uses_primary_button_and_already_in_state_uses_warning(self):
        import re
        from unittest import mock

        solid_danger_re = re.compile(r'class="[^"]*\bbtn--danger\b(?!-outline)')
        admin = _user("admin_warn_cust", ADMIN)
        self.client.force_login(admin)

        active = KhachHang.objects.create(ho_ten="Khách Hoạt Động", so_dien_thoai="0906000001")
        inactive = KhachHang.objects.create(
            ho_ten="Khách Đã Ngừng",
            so_dien_thoai="0906000002",
            trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG,
        )

        # Reversible deactivate confirmation uses primary submit button, NOT solid red danger.
        deact_html = self.client.get(
            reverse("customers:deactivate", args=[active.pk])
        ).content.decode("utf-8")
        self.assertIsNone(solid_danger_re.search(deact_html))
        self.assertIn("btn--primary", deact_html)

        # Deactivating an already inactive customer -> warning message (alert--warning), not error.
        res_deact = self.client.get(
            reverse("customers:deactivate", args=[inactive.pk]), follow=True
        )
        self.assertRedirects(res_deact, reverse("customers:detail", args=[inactive.pk]))
        self.assertContains(res_deact, "alert--warning")
        self.assertNotContains(res_deact, "alert--error")
        self.assertContains(res_deact, "đã ở trạng thái ngừng hoạt động")

        # Concurrent deactivate race raising TrangThaiKhongPhuHopError -> warning message.
        with mock.patch(
            "apps.customers.services.ngung_hoat_dong_khach_hang",
            side_effect=services.TrangThaiKhongPhuHopError("Hồ sơ khách hàng đã ở trạng thái ngừng hoạt động."),
        ):
            res_race = self.client.post(
                reverse("customers:deactivate", args=[active.pk]),
                {"ly_do": "Kiểm thử tranh chấp"},
                follow=True,
            )
        self.assertContains(res_race, "alert--warning")
        self.assertNotContains(res_race, "alert--error")

        # Real failure during deactivate (non-state DiemError) -> remains error.
        with mock.patch(
            "apps.customers.services.ngung_hoat_dong_khach_hang",
            side_effect=services.DiemKhongHopLeError("Lỗi thực sự."),
        ):
            res_err = self.client.post(
                reverse("customers:deactivate", args=[active.pk]),
                {"ly_do": "Kiểm thử lỗi"},
                follow=True,
            )
        self.assertContains(res_err, "alert--error")
        self.assertContains(res_err, "Lỗi thực sự.")

        # Reactivating an already active customer -> warning message, not error.
        res_react = self.client.post(
            reverse("customers:reactivate", args=[active.pk]), follow=True
        )
        self.assertRedirects(res_react, reverse("customers:detail", args=[active.pk]))
        self.assertContains(res_react, "alert--warning")
        self.assertNotContains(res_react, "alert--error")
        self.assertContains(res_react, "đang hoạt động")

        # Blocked deletion remains error.
        services.cong_diem_ban_hang(
            ma_khach_hang=active.pk,
            ma_hoa_don="HD_DEL_ERR",
            gia_tri_thanh_toan=100_000,
            so_tien_moi_diem=10_000,
        )
        res_del_err = self.client.post(
            reverse("customers:delete", args=[active.pk]), follow=True
        )
        self.assertContains(res_del_err, "alert--error")
        self.assertContains(res_del_err, "Không thể xóa")

    def test_customer_and_loyalty_navigation_preserves_vietnamese_filters_page_and_sidebar(self):
        import html as html_lib
        import re
        from urllib.parse import parse_qs, urlparse

        admin = _user("admin_nav_cust", ADMIN)
        self.client.force_login(admin)

        def active_nav_slugs(response):
            return [
                item["slug"]
                for section in response.context["nav_sections"]
                for item in section["items"]
                if item["is_active"]
            ]

        def extract_href(body: str, label: str) -> str:
            match = re.search(
                rf'<a[^>]*href="([^"]+)"[^>]*>{re.escape(label)}</a>', body
            )
            self.assertIsNotNone(match, f"Link {label!r} not found")
            return html_lib.unescape(match.group(1))

        # Create 25 customers with Vietnamese keyword so both lists have 2 pages.
        created = []
        for idx in range(1, 26):
            created.append(
                KhachHang.objects.create(
                    ma_khach_hang=f"KHNV{idx:03d}",
                    ho_ten=f"Nguyễn Thị Phượng {idx:02d}",
                    so_dien_thoai=f"0933000{idx:03d}",
                    diem_hien_tai=100 - idx,
                )
            )
        # Give a page-2 loyalty customer 45 point-history entries (3 pages of points).
        loyalty_page2_cust = created[-2]  # 24th -> page 2 of both lists
        for p_idx in range(45):
            services.cong_diem_ban_hang(
                ma_khach_hang=loyalty_page2_cust.pk,
                ma_hoa_don=f"HDLOY{p_idx:03d}",
                gia_tri_thanh_toan=10_000,
                so_tien_moi_diem=10_000,
            )
        # Keep diem_hien_tai low so loyalty_page2_cust stays on page 2 of loyalty list!
        KhachHang.objects.filter(pk=loyalty_page2_cust.pk).update(diem_hien_tai=1)
        deletable_from_list = created[-1]  # 25th -> page 2, no history
        deletable_from_loyalty = created[-3]  # 23rd -> page 2, no history

        list_url = reverse("customers:list")
        loyalty_url = reverse("customers:loyalty")
        list_filters = {
            "q": "Nguyễn Thị Phượng",
            "trang_thai": TrangThaiKhachHang.DANG_HOAT_DONG,
            "page": "2",
        }
        expected_list_qs = {k: [v] for k, v in list_filters.items()}

        # --- 1. Regular customer list -> detail -> actions -> delete back to customer list ---
        cust_p2 = self.client.get(list_url, list_filters)
        self.assertEqual(cust_p2.status_code, 200)
        self.assertEqual(cust_p2.context["page_obj"].number, 2)
        self.assertEqual(active_nav_slugs(cust_p2), ["customers"])

        cust_detail_href = extract_href(
            cust_p2.content.decode("utf-8"), deletable_from_list.ho_ten
        )
        detail_res = self.client.get(cust_detail_href)
        self.assertEqual(detail_res.status_code, 200)
        self.assertEqual(active_nav_slugs(detail_res), ["customers"])
        detail_html = detail_res.content.decode("utf-8")

        back_to_list = extract_href(detail_html, "Danh sách")
        self.assertEqual(urlparse(back_to_list).path, list_url)
        self.assertEqual(parse_qs(urlparse(back_to_list).query), expected_list_qs)

        # Update cancel & submit preserve context.
        upd_href = extract_href(detail_html, "Cập nhật")
        upd_get = self.client.get(upd_href)
        self.assertEqual(active_nav_slugs(upd_get), ["customers"])
        self.assertEqual(extract_href(upd_get.content.decode("utf-8"), "Hủy"), cust_detail_href)
        upd_post = self.client.post(
            upd_href,
            {
                "ho_ten": deletable_from_list.ho_ten,
                "so_dien_thoai": deletable_from_list.so_dien_thoai,
                "email": "phuong@example.com",
            },
        )
        self.assertEqual(upd_post.status_code, 302)
        self.assertEqual(upd_post["Location"], cust_detail_href)

        # Deactivate cancel & submit preserve context.
        deact_href = extract_href(detail_html, "Ngừng hoạt động")
        deact_get = self.client.get(deact_href)
        self.assertEqual(extract_href(deact_get.content.decode("utf-8"), "Hủy"), cust_detail_href)
        deact_post = self.client.post(deact_href, {"ly_do": "Tạm ngừng kiểm thử"})
        self.assertEqual(deact_post.status_code, 302)
        self.assertEqual(deact_post["Location"], cust_detail_href)

        # Reactivate preserves context.
        after_deact_html = self.client.get(cust_detail_href).content.decode("utf-8")
        react_match = re.search(r'<form[^>]*action="([^"]+reactivate/[^"]*)"', after_deact_html)
        self.assertIsNotNone(react_match)
        react_action = html_lib.unescape(react_match.group(1))
        react_post = self.client.post(react_action)
        self.assertEqual(react_post.status_code, 302)
        self.assertEqual(react_post["Location"], cust_detail_href)

        # Delete cancel returns to detail with context; delete POST returns to customer list page 2.
        del_href = extract_href(detail_html, "Xóa hồ sơ")
        del_get = self.client.get(del_href)
        self.assertEqual(extract_href(del_get.content.decode("utf-8"), "Hủy"), cust_detail_href)
        del_post = self.client.post(del_href)
        self.assertEqual(del_post.status_code, 302)
        self.assertEqual(urlparse(del_post["Location"]).path, list_url)
        self.assertEqual(parse_qs(urlparse(del_post["Location"]).query), expected_list_qs)

        # --- 2. Loyalty list -> detail -> points -> paginate points -> back ---
        loy_p2 = self.client.get(loyalty_url, list_filters)
        self.assertEqual(loy_p2.status_code, 200)
        self.assertEqual(loy_p2.context["page_obj"].number, 2)
        self.assertEqual(active_nav_slugs(loy_p2), ["loyalty"])
        loy_p2_html = loy_p2.content.decode("utf-8")

        loy_detail_href = extract_href(loy_p2_html, loyalty_page2_cust.ho_ten)
        loy_detail_res = self.client.get(loy_detail_href)
        self.assertEqual(loy_detail_res.status_code, 200)
        self.assertEqual(active_nav_slugs(loy_detail_res), ["loyalty"])
        loy_detail_html = loy_detail_res.content.decode("utf-8")

        loy_back_list = extract_href(loy_detail_html, "Danh sách")
        self.assertEqual(urlparse(loy_back_list).path, loyalty_url)
        self.assertEqual(parse_qs(urlparse(loy_back_list).query), expected_list_qs)

        # Open points FROM profile -> returns to profile (no "Danh sách" button), keeps loyalty context.
        pts_from_profile_href = extract_href(loy_detail_html, "Xem toàn bộ lịch sử điểm")
        pts_from_profile_res = self.client.get(pts_from_profile_href)
        self.assertEqual(pts_from_profile_res.status_code, 200)
        self.assertEqual(active_nav_slugs(pts_from_profile_res), ["loyalty"])
        pts_prof_html = pts_from_profile_res.content.decode("utf-8")
        self.assertNotIn(">Danh sách</a>", pts_prof_html)
        self.assertEqual(extract_href(pts_prof_html, "Hồ sơ khách hàng"), loy_detail_href)

        # Paginate points to page 3 (distinct from originating list_page=2!).
        pts_p3_href = extract_href(pts_prof_html, "3")
        self.assertIn("page=3", pts_p3_href)
        pts_p3_res = self.client.get(
            f"{reverse('customers:points', args=[loyalty_page2_cust.pk])}{pts_p3_href}"
            if pts_p3_href.startswith("?")
            else pts_p3_href
        )
        self.assertEqual(pts_p3_res.status_code, 200)
        self.assertEqual(pts_p3_res.context["page_obj"].number, 3)
        self.assertEqual(active_nav_slugs(pts_p3_res), ["loyalty"])
        # Back to profile still preserves list_page=2 (NOT points page 3!).
        self.assertEqual(
            extract_href(pts_p3_res.content.decode("utf-8"), "Hồ sơ khách hàng"),
            loy_detail_href,
        )

        # Blocked delete from loyalty detail redirects back to loyalty detail keeping context.
        blocked_del_href = extract_href(loy_detail_html, "Xóa hồ sơ")
        blocked_del_post = self.client.post(blocked_del_href)
        self.assertEqual(blocked_del_post.status_code, 302)
        self.assertEqual(blocked_del_post["Location"], loy_detail_href)

        # Successful delete of a customer opened from loyalty list redirects to loyalty list page 2.
        loy_del_detail_href = extract_href(loy_p2_html, deletable_from_loyalty.ho_ten)
        loy_del_detail_html = self.client.get(loy_del_detail_href).content.decode("utf-8")
        loy_del_href = extract_href(loy_del_detail_html, "Xóa hồ sơ")
        loy_del_get = self.client.get(loy_del_href)
        self.assertEqual(active_nav_slugs(loy_del_get), ["loyalty"])
        loy_del_post = self.client.post(loy_del_href)
        self.assertEqual(loy_del_post.status_code, 302)
        self.assertEqual(urlparse(loy_del_post["Location"]).path, loyalty_url)
        self.assertEqual(parse_qs(urlparse(loy_del_post["Location"]).query), expected_list_qs)

        # --- 3. Loyalty list -> points directly -> paginate points to page 3 -> back to loyalty page 2 & jump to profile ---
        row_match = re.search(
            rf"<tr\b[^>]*>(?:(?!</tr)[\s\S])*?{re.escape(loyalty_page2_cust.pk)}(?:(?!</tr)[\s\S])*?</tr>",
            loy_p2_html,
        )
        self.assertIsNotNone(row_match)
        direct_pts_href = extract_href(row_match.group(0), "Lịch sử điểm")
        direct_pts_res = self.client.get(direct_pts_href)
        self.assertEqual(direct_pts_res.status_code, 200)
        self.assertEqual(active_nav_slugs(direct_pts_res), ["loyalty"])
        direct_pts_html = direct_pts_res.content.decode("utf-8")

        # Has a way back to loyalty list page 2 AND link to profile keeping loyalty context.
        pts_back_loy = extract_href(direct_pts_html, "Danh sách")
        self.assertEqual(urlparse(pts_back_loy).path, loyalty_url)
        self.assertEqual(parse_qs(urlparse(pts_back_loy).query), expected_list_qs)
        self.assertEqual(extract_href(direct_pts_html, "Hồ sơ khách hàng"), loy_detail_href)

        # Paginate points to page 3: loyalty back link STILL goes to loyalty page 2!
        direct_pts_p3_href = extract_href(direct_pts_html, "3")
        direct_pts_p3 = self.client.get(
            f"{reverse('customers:points', args=[loyalty_page2_cust.pk])}{direct_pts_p3_href}"
            if direct_pts_p3_href.startswith("?")
            else direct_pts_p3_href
        )
        self.assertEqual(direct_pts_p3.status_code, 200)
        self.assertEqual(direct_pts_p3.context["page_obj"].number, 3)
        self.assertEqual(active_nav_slugs(direct_pts_p3), ["loyalty"])
        direct_pts_p3_html = direct_pts_p3.content.decode("utf-8")
        pts_p3_back_loy = extract_href(direct_pts_p3_html, "Danh sách")
        self.assertEqual(urlparse(pts_p3_back_loy).path, loyalty_url)
        self.assertEqual(parse_qs(urlparse(pts_p3_back_loy).query), expected_list_qs)
        self.assertEqual(extract_href(direct_pts_p3_html, "Hồ sơ khách hàng"), loy_detail_href)

        # --- 4. Direct open without context behaves as today; points page=2 does not leak into list_page ---
        plain_detail_url = reverse("customers:detail", args=[loyalty_page2_cust.pk])
        plain_pts_url = reverse("customers:points", args=[loyalty_page2_cust.pk])
        direct_detail = self.client.get(plain_detail_url)
        self.assertEqual(active_nav_slugs(direct_detail), ["customers"])
        self.assertEqual(
            extract_href(direct_detail.content.decode("utf-8"), "Danh sách"),
            list_url,
        )
        direct_pts_page2 = self.client.get(plain_pts_url, {"page": "2"})
        self.assertEqual(direct_pts_page2.status_code, 200)
        self.assertEqual(direct_pts_page2.context["page_obj"].number, 2)
        self.assertEqual(active_nav_slugs(direct_pts_page2), ["customers"])
        direct_pts_p2_html = direct_pts_page2.content.decode("utf-8")
        self.assertNotIn(">Danh sách</a>", direct_pts_p2_html)
        self.assertEqual(extract_href(direct_pts_p2_html, "Hồ sơ khách hàng"), plain_detail_url)

    def test_customer_navigation_drops_malicious_and_malformed_params(self):
        import html as html_lib
        import re

        admin = _user("admin_mal_cust", ADMIN)
        self.client.force_login(admin)
        target = KhachHang.objects.create(ho_ten="Khách Kiểm Thử", so_dien_thoai="0907000001")

        list_url = reverse("customers:list")
        detail_url = reverse("customers:detail", args=[target.pk])
        points_url = reverse("customers:points", args=[target.pk])
        update_url = reverse("customers:update", args=[target.pk])
        deactivate_url = reverse("customers:deactivate", args=[target.pk])
        delete_url = reverse("customers:delete", args=[target.pk])

        malicious = {
            "source": "evil",
            "from": "loyalty",
            "next": "https://evil.example/steal",
            "return_url": "//evil.example",
            "trang_thai": "INVALID_STATUS",
            "list_page": "9999999999999999999999999999",
            "page": "not-a-number",
            "q": "x" * 400,
            "extra": "dropme",
        }

        for url, label, expected in (
            (detail_url, "Danh sách", list_url),
            (points_url, "Hồ sơ khách hàng", detail_url),
            (update_url, "Hủy", detail_url),
            (deactivate_url, "Hủy", detail_url),
            (delete_url, "Hủy", detail_url),
        ):
            with self.subTest(url=url):
                res = self.client.get(url, malicious)
                self.assertEqual(res.status_code, 200)
                body = res.content.decode("utf-8")
                match = re.search(
                    rf'<a[^>]*href="([^"]+)"[^>]*>{re.escape(label)}</a>', body
                )
                self.assertIsNotNone(match)
                self.assertEqual(html_lib.unescape(match.group(1)), expected)
                self.assertNotIn("evil.example", body)
                self.assertNotIn("dropme", body)

        # from=loyalty without source=loyalty is dropped and shows no loyalty list button.
        orphan_from = self.client.get(points_url, {"from": "loyalty", "list_page": "-3"})
        self.assertEqual(orphan_from.status_code, 200)
        self.assertNotContains(orphan_from, ">Danh sách</a>")
        self.assertContains(orphan_from, f'href="{detail_url}"')
