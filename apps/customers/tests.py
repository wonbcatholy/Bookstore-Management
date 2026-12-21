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
