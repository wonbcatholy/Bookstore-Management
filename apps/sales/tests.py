from datetime import time, timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.roles import ADMIN, SALES
from apps.books.models import NhaXuatBan, Sach, TrangThaiKinhDoanh
from apps.customers.models import KhachHang, TrangThaiKhachHang
from apps.inventory.models import TonKho
from apps.store_config.models import StoreConfig

from .models import Cart


class POSTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.cashier = users.create_user(username="cashier")
        cls.other = users.create_user(username="other")
        cls.admin = users.create_user(username="manager")
        cls.cashier.groups.add(Group.objects.get(name=SALES))
        cls.other.groups.add(Group.objects.get(name=SALES))
        cls.admin.groups.add(Group.objects.get(name=ADMIN))
        publisher = NhaXuatBan.objects.create(ma_nha_xuat_ban="NXB1", ten_nha_xuat_ban="NXB")
        cls.book = Sach.objects.create(
            ma_sach="S1", isbn="9786041000001", ten_sach="Sách A",
            nam_xuat_ban=2026, gia_ban_hien_hanh=40000, nha_xuat_ban=publisher,
        )
        TonKho.objects.filter(sach=cls.book).update(so_luong_ton=5)
        StoreConfig.objects.filter(pk=1).update(
            name="Nhà sách A", address="Đường Sách", phone="0123456789",
            amount_per_point=10000, attendance_start=time(8), attendance_end=time(18), revision=1,
        )

    def setUp(self):
        self.url = reverse("sales:pos")
        self.client.force_login(self.cashier)

    def add(self, quantity=1):
        return self.client.post(self.url, {"action": "add", "book": self.book.pk, "quantity": quantity})

    def test_add_merge_reopen_and_validate_stock_without_movement(self):
        self.assertContains(self.client.get(self.url), self.book.ten_sach)
        self.assertRedirects(self.add(2), self.url)
        self.assertRedirects(self.add(2), self.url)
        self.assertContains(self.add(2), "Không đủ tồn kho")
        cart = Cart.objects.get()
        line = cart.lines.get()
        self.assertEqual(line.quantity, 4)
        self.assertContains(self.client.get(self.url), "160000")
        self.assertEqual(TonKho.objects.get(sach=self.book).so_luong_ton, 5)

    def test_rejects_invalid_requests_and_requires_confirmation(self):
        self.assertContains(self.client.post(self.url, {"action": "checkout"}), "Cần thêm ít nhất một sách")
        self.assertContains(self.add(0), "Số lượng phải lớn hơn 0")
        self.assertFalse(Cart.objects.exists())
        self.add()
        line = Cart.objects.get().lines.get()
        response = self.client.post(self.url, {"action": "remove", "line": line.pk})
        self.assertContains(response, "Vui lòng xác nhận")
        self.assertRedirects(self.client.post(self.url, {
            "action": "remove", "line": line.pk, "confirmed": "1",
        }), self.url)
        self.assertFalse(Cart.objects.get().lines.exists())

    def test_create_customer_assigns_it_and_rejects_inactive_customer(self):
        self.add()
        response = self.client.post(self.url, {
            "action": "create_customer", "ho_ten": "Nguyễn Văn An",
            "so_dien_thoai": "0987654321", "email": "",
        })
        self.assertRedirects(response, self.url)
        cart = Cart.objects.get()
        self.assertEqual(cart.customer.ho_ten, "Nguyễn Văn An")
        inactive = KhachHang.objects.create(
            ho_ten="Khách ngừng", so_dien_thoai="0901234567",
            trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG,
        )
        self.assertContains(self.client.post(self.url, {
            "action": "choose_customer", "customer": inactive.pk,
        }), "Hồ sơ khách hàng đã ngừng hoạt động")
        self.assertEqual(Cart.objects.get().customer_id, cart.customer_id)

    def test_checkout_revalidates_stock_and_shows_price_change(self):
        self.add(2)
        cart = Cart.objects.get()
        line = cart.lines.get()
        preview = reverse("sales:invoice_preview", args=[cart.pk])
        Sach.objects.filter(pk=self.book.pk).update(gia_ban_hien_hanh=45000)
        StoreConfig.objects.filter(pk=1).update(amount_per_point=5000)
        self.assertRedirects(self.client.post(self.url, {"action": "checkout"}), preview)
        self.assertContains(self.client.get(preview), "Giá đã thay đổi")
        self.assertContains(self.client.post(preview, {f"price_{line.pk}": "45000"}), "90000")
        self.assertEqual(cart.config_snapshot["amount_per_point"], 10000)
        self.assertEqual(cart.lines.get().unit_price, 40000)
        TonKho.objects.filter(sach=self.book).update(so_luong_ton=1)
        self.assertContains(self.client.post(self.url, {"action": "checkout"}), "chỉ còn 1 cuốn")
        Sach.objects.filter(pk=self.book.pk).update(trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH)
        self.assertContains(self.client.get(self.url), "đã ngừng kinh doanh")

    def test_other_cashier_cannot_access_cart_admin_can_edit(self):
        self.add()
        cart = Cart.objects.get()
        manage_url = reverse("sales:manage_cart", args=[cart.pk])
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])
        coworker_browser = Client()
        coworker_browser.force_login(self.other)
        self.assertEqual(coworker_browser.get(preview_url).status_code, 404)
        self.assertEqual(coworker_browser.get(manage_url).status_code, 403)
        admin_browser = Client()
        admin_browser.force_login(self.admin)
        self.assertContains(admin_browser.get(manage_url), self.book.ten_sach)
        self.assertEqual(admin_browser.post(manage_url, {"action": "checkout"}).status_code, 403)
        self.assertRedirects(admin_browser.post(manage_url, {
            "action": "quantity", "line": cart.lines.get().pk, "quantity": 3,
        }), manage_url)
        self.assertEqual(cart.lines.get().quantity, 3)

    def test_expired_session_cleanup_preserves_converted_cart(self):
        self.add()
        cart = Cart.objects.get()
        converted = Cart.objects.create(
            owner=self.cashier, session=cart.session,
            config_snapshot=cart.config_snapshot, converted_at=timezone.now(),
        )
        Session.objects.filter(pk=cart.session_id).update(expire_date=timezone.now() - timedelta(minutes=1))
        call_command("clearsessions", stdout=StringIO())
        self.assertFalse(Cart.objects.filter(pk=cart.pk).exists())
        converted.refresh_from_db()
        self.assertIsNone(converted.session_id)
