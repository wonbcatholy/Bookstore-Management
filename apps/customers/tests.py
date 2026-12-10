"""Tests cho phân hệ khách hàng (CN12): model, phân quyền, tìm kiếm, thêm, sửa."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from apps.accounts.roles import ADMIN, INVENTORY, SALES

from .forms import KhachHangForm
from .models import KhachHang, TrangThaiKhachHang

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
