"""Tests cho bán hàng tại quầy (CN15), quản lý giỏ mở, xem trước & lập hóa đơn (CN14/CN16)."""

from datetime import time, timedelta
from io import StringIO
import re
from unittest import mock, skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.db import DatabaseError, connection
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.models import NhaXuatBan, Sach, TrangThaiKinhDoanh
from apps.common.sqlite_threads import SQLiteNhieuLuongMixin
from apps.customers.models import KhachHang, LichSuDiem, TrangThaiKhachHang
from apps.inventory.models import TonKho
from apps.store_config.models import StoreConfig

from . import pos_services, services
from .models import Cart, CartLine, ChiTietHoaDon, HoaDon, ThanhToan, TrangThaiThanhToan

User = get_user_model()
PASSWORD = "Password@123"


def _configure_store(**overrides):
    defaults = {
        "name": "Nhà sách A",
        "address": "12 Đường Sách",
        "phone": "0123456789",
        "amount_per_point": 10000,
        "attendance_start": time(8, 0),
        "attendance_end": time(18, 0),
        "invoice_note": "Cảm ơn quý khách.",
        "revision": 1,
    }
    defaults.update(overrides)
    StoreConfig.objects.filter(pk=1).update(**defaults)


def _active_nav_slugs(response):
    return [
        item["slug"]
        for section in response.context["nav_sections"]
        for item in section["items"]
        if item["is_active"]
    ]


class POSBaseTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cashier = User.objects.create_user(
            username="cashier", password=PASSWORD, first_name="Minh", last_name="Anh"
        )
        cls.other = User.objects.create_user(username="other", password=PASSWORD)
        cls.admin = User.objects.create_user(username="manager", password=PASSWORD)
        cls.admin_sales = User.objects.create_user(username="lead_sales", password=PASSWORD)
        cls.inv_user = User.objects.create_user(username="inv_user", password=PASSWORD)
        cls.no_role = User.objects.create_user(username="no_role", password=PASSWORD)

        cls.cashier.groups.add(Group.objects.get(name=SALES))
        cls.other.groups.add(Group.objects.get(name=SALES))
        cls.admin.groups.add(Group.objects.get(name=ADMIN))
        cls.admin_sales.groups.add(Group.objects.get(name=ADMIN), Group.objects.get(name=SALES))
        cls.inv_user.groups.add(Group.objects.get(name=INVENTORY))

        cls.publisher = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB1", ten_nha_xuat_ban="NXB Trẻ"
        )
        cls.book = Sach.objects.create(
            ma_sach="S1",
            isbn="9786041000001",
            ten_sach="Đắc Nhân Tâm",
            nam_xuat_ban=2026,
            gia_ban_hien_hanh=40000,
            nha_xuat_ban=cls.publisher,
        )
        cls.book2 = Sach.objects.create(
            ma_sach="S2",
            isbn="9786041000002",
            ten_sach="Lập Trình Python",
            nam_xuat_ban=2026,
            gia_ban_hien_hanh=60000,
            nha_xuat_ban=cls.publisher,
        )
        TonKho.objects.filter(sach=cls.book).update(so_luong_ton=10)
        TonKho.objects.filter(sach=cls.book2).update(so_luong_ton=10)
        _configure_store()

    def setUp(self):
        self.url = reverse("sales:pos")
        self.client.force_login(self.cashier)

    def _current_cart_id(self, client=None) -> str:
        c = client or self.client
        session_key = c.session.session_key
        if not session_key:
            return ""
        cart = (
            pos_services.active_carts()
            .filter(session_id=session_key)
            .only("pk")
            .first()
        )
        return str(cart.pk) if cart else ""

    def post_pos(self, payload, *, client=None, cart_id=None):
        c = client or self.client
        data = dict(payload)
        if cart_id is None:
            data.setdefault("cart_id", self._current_cart_id(c))
        else:
            data["cart_id"] = cart_id
        return c.post(self.url, data)

    def add(self, quantity=1, book=None, client=None, cart_id=None):
        return self.post_pos(
            {"action": "add", "book": (book or self.book).pk, "quantity": quantity},
            client=client,
            cart_id=cart_id,
        )

    def preview_post_payload(self, preview_response, *, action="create_invoice", price_overrides=None):
        cart = preview_response.context["cart"]
        rows = preview_response.context["rows"]
        data = {
            "action": action,
            "cart_state": preview_response.context["cart_state"],
        }
        overrides = price_overrides or {}
        for row in rows:
            line_pk = row["line"].pk
            data[f"seen_price_{line_pk}"] = str(row["current"])
            data[f"price_{line_pk}"] = overrides.get(
                line_pk,
                str(row["current"]) if row["selected_choice"] == "new" else "old",
            )
        return cart, data


class POSNavigationAndAccessTests(POSBaseTestCase):
    def test_anonymous_redirected_to_login(self):
        self.client.logout()
        for url in (
            reverse("sales:pos"),
            reverse("sales:cart_list"),
            reverse("sales:manage_cart", args=[1]),
            reverse("sales:invoice_preview", args=[1]),
        ):
            with self.subTest(url=url):
                res = self.client.get(url)
                self.assertRedirects(
                    res, f"{reverse('login')}?next={url}", fetch_redirect_response=False
                )

    def test_disallowed_roles_receive_403(self):
        self.add(1)
        cart = Cart.objects.get()
        post_urls = [
            reverse("sales:pos"),
            reverse("sales:manage_cart", args=[cart.pk]),
            reverse("sales:invoice_preview", args=[cart.pk]),
        ]
        cart_list_url = reverse("sales:cart_list")
        for user in (self.inv_user, self.no_role):
            self.client.force_login(user)
            with self.subTest(user=user.username, url=cart_list_url):
                self.assertEqual(self.client.get(cart_list_url).status_code, 403)
                self.assertEqual(self.client.post(cart_list_url).status_code, 405)
            for url in post_urls:
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.get(url).status_code, 403)
                    self.assertEqual(self.client.post(url, {"action": "add"}).status_code, 403)

    def test_admin_without_sales_redirected_from_pos_and_restricted_on_manage(self):
        self.add(2)
        cart = Cart.objects.get()
        line = cart.lines.get()
        manage_url = reverse("sales:manage_cart", args=[cart.pk])
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])

        admin_client = Client()
        admin_client.force_login(self.admin)

        self.assertRedirects(admin_client.get(self.url), reverse("sales:cart_list"))
        self.assertEqual(admin_client.post(self.url, {"action": "add"}).status_code, 403)
        self.assertEqual(admin_client.get(preview_url).status_code, 403)
        self.assertEqual(admin_client.post(preview_url, {"action": "create_invoice"}).status_code, 403)

        list_res = admin_client.get(reverse("sales:cart_list"))
        self.assertEqual(list_res.status_code, 200)
        self.assertContains(list_res, f"Giỏ #{cart.pk}")
        self.assertContains(list_res, "80.000 ₫")

        manage_res = admin_client.get(manage_url)
        self.assertContains(manage_res, self.book.ten_sach)
        self.assertNotContains(manage_res, "Chuyển lập hóa đơn")

        for forbidden_action in ("checkout", "add", "choose_customer", "create_customer", "retail"):
            with self.subTest(action=forbidden_action):
                self.assertEqual(
                    admin_client.post(manage_url, {"action": forbidden_action}).status_code,
                    403,
                )

        self.assertContains(
            admin_client.post(manage_url, {"action": "remove", "line": line.pk}),
            "Vui lòng xác nhận",
        )
        self.assertRedirects(
            admin_client.post(manage_url, {"action": "quantity", "line": line.pk, "quantity": 3}),
            manage_url,
        )
        self.assertEqual(CartLine.objects.get(pk=line.pk).quantity, 3)

        self.assertRedirects(
            admin_client.post(manage_url, {"action": "clear", "confirmed": "1"}),
            manage_url,
        )
        self.assertFalse(cart.lines.exists())

    def test_other_cashier_cannot_access_cart(self):
        self.add(1)
        cart = Cart.objects.get()
        coworker = Client()
        coworker.force_login(self.other)

        self.assertEqual(coworker.get(reverse("sales:invoice_preview", args=[cart.pk])).status_code, 404)
        self.assertEqual(
            coworker.post(reverse("sales:invoice_preview", args=[cart.pk]), {"action": "create_invoice"}).status_code,
            404,
        )
        self.assertEqual(coworker.get(reverse("sales:manage_cart", args=[cart.pk])).status_code, 403)
        self.assertEqual(coworker.get(reverse("sales:cart_list")).status_code, 403)

    def test_same_cashier_separate_sessions_have_separate_carts(self):
        self.add(1)
        cart1 = Cart.objects.get()
        second_browser = Client()
        second_browser.force_login(self.cashier)
        self.assertRedirects(self.add(2, book=self.book2, client=second_browser), self.url)
        self.assertEqual(Cart.objects.count(), 2)
        cart2 = Cart.objects.exclude(pk=cart1.pk).get()
        self.assertEqual(cart1.lines.get().book_id, self.book.pk)
        self.assertEqual(cart2.lines.get().book_id, self.book2.pk)
        self.assertEqual(
            self.client.get(reverse("sales:invoice_preview", args=[cart2.pk])).status_code,
            404,
        )

    def test_active_menu_item_highlighting(self):
        self.add(1)
        cart = Cart.objects.get()

        self.assertEqual(_active_nav_slugs(self.client.get(self.url)), ["pos"])
        self.assertEqual(
            _active_nav_slugs(self.client.get(reverse("sales:invoice_preview", args=[cart.pk]))),
            ["pos"],
        )

        lead = Client()
        lead.force_login(self.admin_sales)
        self.assertEqual(_active_nav_slugs(lead.get(reverse("sales:pos"))), ["pos"])
        self.assertEqual(_active_nav_slugs(lead.get(reverse("sales:cart_list"))), ["pos"])
        self.assertEqual(
            _active_nav_slugs(lead.get(reverse("sales:manage_cart", args=[cart.pk]))),
            ["pos"],
        )
        self.assertEqual(_active_nav_slugs(lead.get(reverse("store_settings"))), ["store-settings"])

        hoa_don = services.lap_hoa_don(
            nguoi_lap=self.cashier,
            ma_gio_hang="MENU-TEST-01",
            dong_hang=[services.DongHoaDon(self.book.pk, 1, 40000)],
        )
        self.assertEqual(_active_nav_slugs(self.client.get(reverse("sales:invoice_list"))), ["invoices"])
        self.assertEqual(
            _active_nav_slugs(self.client.get(reverse("sales:invoice_detail", args=[hoa_don.pk]))),
            ["invoices"],
        )
        self.assertEqual(
            _active_nav_slugs(self.client.get(reverse("sales:invoice_payment", args=[hoa_don.pk]))),
            ["invoices"],
        )


class POSCartOperationTests(POSBaseTestCase):
    def test_add_merge_reopen_and_validate_stock_without_movement(self):
        TonKho.objects.filter(sach=self.book).update(so_luong_ton=5)
        self.assertContains(self.client.get(self.url), self.book.ten_sach)
        self.assertRedirects(self.add(2), self.url)
        self.assertRedirects(self.add(2), self.url)
        self.assertContains(self.add(2), "Không đủ tồn kho")
        cart = Cart.objects.get()
        line = cart.lines.get()
        self.assertEqual(line.quantity, 4)
        self.assertContains(self.client.get(self.url), "160.000 ₫")
        self.assertEqual(TonKho.objects.get(sach=self.book).so_luong_ton, 5)

    def test_rejects_invalid_requests_and_requires_confirmation(self):
        self.assertContains(self.post_pos({"action": "checkout"}), "Cần thêm ít nhất một sách")
        self.assertContains(self.add(0), "Số lượng phải lớn hơn 0")
        self.assertFalse(Cart.objects.exists())

        self.add(1)
        line = Cart.objects.get().lines.get()
        response = self.post_pos({"action": "remove", "line": line.pk})
        self.assertContains(response, "Vui lòng xác nhận")
        self.assertRedirects(
            self.post_pos({"action": "remove", "line": line.pk, "confirmed": "1"}),
            self.url,
        )
        self.assertFalse(Cart.objects.get().lines.exists())

        self.add(1)
        response = self.post_pos({"action": "clear"})
        self.assertContains(response, "Vui lòng xác nhận")
        self.assertRedirects(
            self.post_pos({"action": "clear", "confirmed": "1"}),
            self.url,
        )
        self.assertFalse(Cart.objects.get().lines.exists())

    def test_create_choose_retail_customer_and_keep_input_on_error(self):
        self.add(1)
        bad_res = self.post_pos(
            {
                "action": "create_customer",
                "ho_ten": "Trần Văn Bình",
                "so_dien_thoai": "123",
                "email": "bad-email",
            }
        )
        self.assertEqual(bad_res.status_code, 200)
        self.assertTrue(bad_res.context["show_customer_form"])
        self.assertContains(bad_res, 'value="Trần Văn Bình"')
        self.assertContains(bad_res, 'value="123"')

        response = self.post_pos(
            {
                "action": "create_customer",
                "ho_ten": "Nguyễn Văn An",
                "so_dien_thoai": "0987654321",
                "email": "",
            }
        )
        self.assertRedirects(response, self.url)
        cart = Cart.objects.get()
        self.assertEqual(cart.customer.ho_ten, "Nguyễn Văn An")

        inactive = KhachHang.objects.create(
            ho_ten="Khách ngừng",
            so_dien_thoai="0901234567",
            trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG,
        )
        self.assertContains(
            self.post_pos({"action": "choose_customer", "customer": inactive.pk}),
            "Hồ sơ khách hàng đã ngừng hoạt động",
        )
        self.assertEqual(Cart.objects.get().customer_id, cart.customer_id)

        self.assertRedirects(self.post_pos({"action": "retail"}), self.url)
        self.assertIsNone(Cart.objects.get().customer_id)

        active = KhachHang.objects.create(ho_ten="Đào Thị Bình", so_dien_thoai="0912345678")
        self.assertRedirects(
            self.post_pos({"action": "choose_customer", "customer": active.pk}),
            self.url,
        )
        self.assertEqual(Cart.objects.get().customer_id, active.pk)

        KhachHang.objects.filter(pk=active.pk).update(trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG)
        self.assertContains(self.client.get(self.url), "Khách hàng đã ngừng hoạt động")
        self.assertContains(
            self.post_pos({"action": "checkout"}),
            "Khách hàng đã ngừng hoạt động",
        )

    def test_discontinued_book_reported_and_refused_in_cart(self):
        self.add(2)
        cart = Cart.objects.get()
        line = cart.lines.get()
        Sach.objects.filter(pk=self.book.pk).update(
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH
        )
        self.assertContains(self.client.get(self.url), "đã ngừng kinh doanh")
        self.assertContains(
            self.post_pos({"action": "quantity", "line": line.pk, "quantity": 3}),
            "đã ngừng kinh doanh",
        )
        self.assertContains(
            self.post_pos({"action": "checkout"}),
            "đã ngừng kinh doanh",
        )
        self.assertEqual(CartLine.objects.get(pk=line.pk).quantity, 2)

    def test_stale_tab_cannot_modify_next_cart_or_create_customer(self):
        """Regression test (finding 2): stale tab targeting cart 1 never acts on cart 2."""
        customer1 = KhachHang.objects.create(ho_ten="Khách Giỏ 2", so_dien_thoai="0901000001")
        customer2 = KhachHang.objects.create(ho_ten="Khách Khác", so_dien_thoai="0901000002")

        # Tab A opens cart 1 and renders all cart forms pointing to cart 1.
        self.assertRedirects(self.add(2, book=self.book), self.url)
        cart1 = Cart.objects.get()
        tab_a_page = self.client.get(self.url)
        self.assertContains(tab_a_page, f'<input type="hidden" name="cart_id" value="{cart1.pk}">')

        # Cart 1 is invoiced (e.g. in Tab B).
        preview_url = reverse("sales:invoice_preview", args=[cart1.pk])
        preview_res = self.client.get(preview_url)
        _, inv_payload = self.preview_post_payload(preview_res, action="create_invoice")
        self.assertEqual(self.client.post(preview_url, inv_payload).status_code, 302)
        self.assertEqual(HoaDon.objects.count(), 1)

        # Next sale (Cart 2) starts in the same session.
        self.assertRedirects(self.add(1, book=self.book2), self.url)
        cart2 = Cart.objects.filter(converted_at__isnull=True).get()
        self.assertNotEqual(cart2.pk, cart1.pk)
        self.assertRedirects(
            self.post_pos({"action": "choose_customer", "customer": customer1.pk}),
            self.url,
        )
        line2 = cart2.lines.get()

        # Submitting EVERY form from stale Tab A (cart_id=cart1.pk) must be refused.
        stale_actions = [
            {"action": "add", "book": self.book.pk, "quantity": "1"},
            {"action": "quantity", "line": str(line2.pk), "quantity": "5"},
            {"action": "remove", "line": str(line2.pk), "confirmed": "1"},
            {"action": "clear", "confirmed": "1"},
            {"action": "retail"},
            {"action": "choose_customer", "customer": customer2.pk},
            {
                "action": "create_customer",
                "ho_ten": "Khách Tab Cũ",
                "so_dien_thoai": "0909888777",
                "email": "",
            },
            {"action": "checkout"},
        ]
        for payload in stale_actions:
            with self.subTest(action=payload["action"]):
                res = self.post_pos(payload, cart_id=str(cart1.pk))
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "không còn là giỏ đang mở")
                self.assertContains(res, f"Giỏ #{cart2.pk}")
                self.assertEqual(res.context["cart"].pk, cart2.pk)

        # Verify database state: Cart 2 and customers are completely untouched.
        cart2.refresh_from_db()
        self.assertEqual(cart2.customer_id, customer1.pk)
        self.assertIsNone(cart2.converted_at)
        self.assertEqual(
            list(cart2.lines.values_list("book_id", "quantity")),
            [(self.book2.pk, 1)],
        )
        self.assertFalse(KhachHang.objects.filter(so_dien_thoai="0909888777").exists())
        self.assertEqual(HoaDon.objects.count(), 1)

    def test_empty_tab_cannot_silently_modify_cart_opened_meanwhile(self):
        """Regression test (finding 2): empty-rendered page starts first sale, refuses if cart already opened."""
        customer = KhachHang.objects.create(ho_ten="Khách Mới", so_dien_thoai="0902000001")

        # Empty page renders forms with cart_id="" and can start the first sale.
        empty_page = self.client.get(self.url)
        self.assertContains(empty_page, '<input type="hidden" name="cart_id" value="">')
        self.assertRedirects(self.add(1, book=self.book, cart_id=""), self.url)
        cart1 = Cart.objects.get()

        # Normal subsequent adds with current cart_id work seamlessly.
        self.assertRedirects(self.add(2, book=self.book, cart_id=str(cart1.pk)), self.url)
        self.assertEqual(cart1.lines.get().quantity, 3)

        # Another tab that was rendered before cart1 opened submits with cart_id="".
        for payload in (
            {"action": "add", "book": self.book2.pk, "quantity": "1"},
            {"action": "choose_customer", "customer": customer.pk},
            {
                "action": "create_customer",
                "ho_ten": "Khách Tab Trống",
                "so_dien_thoai": "0909777666",
                "email": "",
            },
        ):
            with self.subTest(action=payload["action"]):
                res = self.post_pos(payload, cart_id="")
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "Một giỏ hàng khác đã được mở")
                self.assertContains(res, f"Giỏ #{cart1.pk}")

        # Cart 1 was not silently modified and no customer was created.
        cart1.refresh_from_db()
        self.assertIsNone(cart1.customer_id)
        self.assertEqual(
            list(cart1.lines.values_list("book_id", "quantity")),
            [(self.book.pk, 3)],
        )
        self.assertFalse(KhachHang.objects.filter(so_dien_thoai="0909777666").exists())

    def test_store_not_configured_refuses_actions_and_links_admin_sales(self):
        StoreConfig.objects.filter(pk=1).update(revision=0)

        sales_res = self.client.get(self.url)
        self.assertEqual(sales_res.status_code, 200)
        self.assertContains(sales_res, "Cửa hàng chưa được cấu hình")
        self.assertNotContains(sales_res, reverse("store_settings"))

        for payload in (
            {"action": "add", "book": self.book.pk, "quantity": "1"},
            {"action": "checkout"},
            {
                "action": "create_customer",
                "ho_ten": "Khách Mới",
                "so_dien_thoai": "0909999999",
                "email": "",
            },
        ):
            with self.subTest(payload=payload):
                res = self.post_pos(payload)
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "Cửa hàng chưa được cấu hình")
        self.assertFalse(Cart.objects.exists())
        self.assertFalse(KhachHang.objects.filter(so_dien_thoai="0909999999").exists())

        lead = Client()
        lead.force_login(self.admin_sales)
        lead_res = lead.get(self.url)
        self.assertEqual(lead_res.status_code, 200)
        self.assertContains(lead_res, "Cửa hàng chưa được cấu hình")
        self.assertContains(lead_res, reverse("store_settings"))

        StoreConfig.objects.all().delete()
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertContains(self.add(1), "Cửa hàng chưa được cấu hình")

    def test_accent_insensitive_book_and_customer_search(self):
        Sach.objects.create(
            ma_sach="S_STOP",
            isbn="9786041000099",
            ten_sach="Đắc Nhân Tâm Ngừng Bán",
            nam_xuat_ban=2025,
            gia_ban_hien_hanh=30000,
            nha_xuat_ban=self.publisher,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
        )
        KhachHang.objects.create(ho_ten="Đào Thị Bích Ngọc", so_dien_thoai="0905111222")
        KhachHang.objects.create(
            ho_ten="Đào Văn Ngừng",
            so_dien_thoai="0905111333",
            trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG,
        )

        res = self.client.get(self.url, {"book_q": "dac nhan"})
        self.assertContains(res, "Đắc Nhân Tâm")
        self.assertNotContains(res, "Lập Trình Python")
        self.assertNotContains(res, "Đắc Nhân Tâm Ngừng Bán")

        self.assertContains(self.client.get(self.url, {"book_q": "9786041000002"}), "Lập Trình Python")
        self.assertContains(self.client.get(self.url, {"book_q": "s2"}), "Lập Trình Python")

        res = self.client.get(self.url, {"customer_q": "dao thi bich"})
        self.assertContains(res, "Đào Thị Bích Ngọc")
        self.assertNotContains(res, "Đào Văn Ngừng")

        res_phone = self.client.get(self.url, {"customer_q": "0905 111 222"})
        self.assertContains(res_phone, "Đào Thị Bích Ngọc")

    def test_bad_inputs_never_500_and_quantity_input_preserved_on_error(self):
        self.add(1)
        cart = Cart.objects.get()
        line = cart.lines.get()

        huge_id = 999999999999999999999999999
        self.assertEqual(
            self.client.get(reverse("sales:invoice_preview", args=[huge_id])).status_code,
            404,
        )
        admin_client = Client()
        admin_client.force_login(self.admin)
        self.assertEqual(
            admin_client.get(reverse("sales:manage_cart", args=[huge_id])).status_code,
            404,
        )

        for bad_page in ("abc", "-1", "0", "99999999999999999999", "9" * 5000):
            with self.subTest(page=bad_page[:20]):
                self.assertEqual(self.client.get(self.url, {"page": bad_page}).status_code, 200)
                self.assertEqual(
                    admin_client.get(reverse("sales:cart_list"), {"page": bad_page}).status_code,
                    200,
                )

        bad_posts = [
            {},
            {"action": "unknown", "cart_id": str(cart.pk)},
            {"action": "add", "book": self.book.pk, "quantity": "1", "cart_id": "abc"},
            {"action": "add", "book": self.book.pk, "quantity": "1", "cart_id": "9" * 40},
            {"action": "add", "book": self.book.pk, "quantity": "abc", "cart_id": str(cart.pk)},
            {"action": "add", "book": self.book.pk, "quantity": "-5", "cart_id": str(cart.pk)},
            {"action": "add", "book": self.book.pk, "quantity": "9" * 5000, "cart_id": str(cart.pk)},
            {"action": "add", "book": "KHONG_TON_TAI", "quantity": "1", "cart_id": str(cart.pk)},
            {"action": "add", "book": "S1\x00bad", "quantity": "1", "cart_id": str(cart.pk)},
            {"action": "quantity", "line": "abc", "quantity": "1", "cart_id": str(cart.pk)},
            {"action": "quantity", "line": "9" * 40, "quantity": "1", "cart_id": str(cart.pk)},
            {"action": "quantity", "line": "999999", "quantity": "1", "cart_id": str(cart.pk)},
            {"action": "quantity", "line": str(line.pk), "quantity": "0", "cart_id": str(cart.pk)},
            {"action": "remove", "line": "not-an-id", "confirmed": "1", "cart_id": str(cart.pk)},
            {"action": "choose_customer", "customer": "KH_BAD\x00", "cart_id": str(cart.pk)},
            {"action": "choose_customer", "customer": "KH_NOPE", "cart_id": str(cart.pk)},
        ]
        for payload in bad_posts:
            with self.subTest(payload=str(payload)[:80]):
                res = self.client.post(self.url, payload)
                self.assertEqual(res.status_code, 200)
                self.assertTrue(res.context["errors"])

        res = self.post_pos({"action": "quantity", "line": line.pk, "quantity": "99"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'value="99"')

    def test_large_unpayable_or_uninvoiceable_totals_refused(self):
        expensive = Sach.objects.create(
            ma_sach="S_BIG",
            isbn="9786041000088",
            ten_sach="Sách Siêu Đắt",
            nam_xuat_ban=2026,
            gia_ban_hien_hanh=600_000_000_000_000,
            nha_xuat_ban=self.publisher,
        )
        TonKho.objects.filter(sach=expensive).update(so_luong_ton=10)

        res = self.add(2, book=expensive)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "vượt mức tối đa")
        self.assertFalse(Cart.objects.exists())

        self.assertRedirects(self.add(1, book=expensive), self.url)
        res2 = self.add(1, book=expensive)
        self.assertEqual(res2.status_code, 200)
        self.assertContains(res2, "vượt mức tối đa")
        cart = Cart.objects.get()
        line = cart.lines.get()
        self.assertEqual(line.quantity, 1)

        Sach.objects.filter(pk=expensive.pk).update(gia_ban_hien_hanh=1_500_000_000_000_000)
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])
        preview_res = self.client.get(preview_url)
        _, payload = self.preview_post_payload(
            preview_res,
            action="create_invoice",
            price_overrides={line.pk: "1500000000000000"},
        )
        post_res = self.client.post(preview_url, payload)
        self.assertEqual(post_res.status_code, 200)
        self.assertContains(post_res, "vượt mức tối đa")
        self.assertEqual(HoaDon.objects.count(), 0)
        cart.refresh_from_db()
        self.assertIsNone(cart.converted_at)


class POSCheckoutAndPaymentTests(POSBaseTestCase):
    def test_end_to_end_cart_to_invoice_to_payment_stock_and_points(self):
        customer = KhachHang.objects.create(ho_ten="Nguyễn Văn An", so_dien_thoai="0901112233")
        self.assertRedirects(self.add(2), self.url)
        self.assertRedirects(
            self.post_pos({"action": "choose_customer", "customer": customer.pk}),
            self.url,
        )
        cart = Cart.objects.get()
        _configure_store(name="Nhà sách Mới", amount_per_point=5000, revision=2)

        preview_url = reverse("sales:invoice_preview", args=[cart.pk])
        self.assertRedirects(self.post_pos({"action": "checkout"}), preview_url)

        preview_res = self.client.get(preview_url)
        self.assertContains(preview_res, "80.000 ₫")
        self.assertContains(preview_res, customer.ho_ten)

        _, payload = self.preview_post_payload(preview_res, action="create_invoice")
        create_res = self.client.post(preview_url, payload)

        hoa_don = HoaDon.objects.get()
        payment_url = reverse("sales:invoice_payment", args=[hoa_don.pk])
        self.assertRedirects(create_res, payment_url)

        self.assertEqual(hoa_don.ma_gio_hang, cart.invoice_source_id)
        self.assertEqual(hoa_don.ma_gio_hang, f"POS-CART-{cart.pk}")
        self.assertEqual(hoa_don.tong_thanh_toan, 80000)
        self.assertEqual(hoa_don.tham_so_diem_da_chot, 10000)
        self.assertEqual(hoa_don.khach_hang_id, customer.pk)
        self.assertEqual(
            hoa_don.thong_tin_mau_in_da_ghi_nhan,
            "Nhà sách A\n12 Đường Sách\n0123456789\nCảm ơn quý khách.",
        )
        self.assertEqual(hoa_don.chi_tiet.get().don_gia_da_ghi_nhan, 40000)
        self.assertEqual(hoa_don.chi_tiet.get().so_luong, 2)
        self.assertEqual(TonKho.objects.get(sach=self.book).so_luong_ton, 10)
        cart.refresh_from_db()
        self.assertIsNotNone(cart.converted_at)

        print_res = self.client.get(reverse("sales:invoice_print", args=[hoa_don.pk]))
        for text in ("Nhà sách A", "12 Đường Sách", "0123456789", "Cảm ơn quý khách."):
            self.assertContains(print_res, text)

        pay_res = self.client.post(
            payment_url,
            {"phuong_thuc": "TIEN_MAT", "so_tien_khach_tra": "100000"},
        )
        self.assertRedirects(pay_res, reverse("sales:invoice_detail", args=[hoa_don.pk]))
        hoa_don.refresh_from_db()
        self.assertEqual(hoa_don.trang_thai_thanh_toan, TrangThaiThanhToan.PAID)
        self.assertEqual(ThanhToan.objects.get(hoa_don=hoa_don).tien_tra_lai, 20000)
        self.assertEqual(TonKho.objects.get(sach=self.book).so_luong_ton, 8)
        customer.refresh_from_db()
        self.assertEqual(customer.diem_hien_tai, 8)
        self.assertEqual(LichSuDiem.objects.get(hoa_don=hoa_don).so_diem_thay_doi, 8)

    def test_price_change_choices_old_vs_new_and_recalculate(self):
        self.add(2, book=self.book)
        self.add(1, book=self.book2)
        cart = Cart.objects.get()
        line1 = cart.lines.get(book=self.book)
        line2 = cart.lines.get(book=self.book2)
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])

        Sach.objects.filter(pk=self.book.pk).update(gia_ban_hien_hanh=45000)
        Sach.objects.filter(pk=self.book2.pk).update(gia_ban_hien_hanh=70000)

        get_res = self.client.get(preview_url)
        self.assertContains(get_res, "Giá đã thay đổi")

        recalc_res = self.client.post(
            preview_url,
            {f"price_{line1.pk}": "45000", f"price_{line2.pk}": "old"},
        )
        self.assertEqual(recalc_res.status_code, 200)
        self.assertContains(recalc_res, "150.000 ₫")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertEqual(cart.lines.get(pk=line1.pk).unit_price, 40000)

        _, payload = self.preview_post_payload(recalc_res, action="create_invoice")
        create_res = self.client.post(preview_url, payload)
        hoa_don = HoaDon.objects.get()
        self.assertRedirects(create_res, reverse("sales:invoice_payment", args=[hoa_don.pk]))
        self.assertEqual(hoa_don.tong_thanh_toan, 150000)
        prices = dict(hoa_don.chi_tiet.values_list("sach_id", "don_gia_da_ghi_nhan"))
        self.assertEqual(prices, {self.book.pk: 45000, self.book2.pk: 60000})

    def test_direct_create_invoice_with_changed_price_reconfirms_before_creating(self):
        """Regression test (finding 1): selecting a different price and clicking Lập hóa đơn
        directly must refresh the preview with the new total first, creating nothing until confirmed."""
        self.add(2, book=self.book)
        cart = Cart.objects.get()
        line = cart.lines.get()
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])

        # Book price increases from 40.000 to 50.000; initial preview displays 80.000 ₫.
        Sach.objects.filter(pk=self.book.pk).update(gia_ban_hien_hanh=50000)
        initial_res = self.client.get(preview_url)
        self.assertContains(initial_res, "80.000 ₫")

        # Cashier picks 50.000 and presses "Lập hóa đơn" directly (no JS, never saw 100.000 ₫).
        _, first_payload = self.preview_post_payload(
            initial_res,
            action="create_invoice",
            price_overrides={line.pk: "50000"},
        )
        reconfirm_res = self.client.post(preview_url, first_payload)
        self.assertEqual(reconfirm_res.status_code, 200)
        self.assertContains(reconfirm_res, "Tổng tiền đã được cập nhật")
        self.assertContains(reconfirm_res, "100.000 ₫")
        self.assertEqual(reconfirm_res.context["rows"][0]["selected_choice"], "new")
        self.assertEqual(reconfirm_res.context["total"], 100000)
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)

        # Pressing "Lập hóa đơn" again after seeing 100.000 ₫ creates the invoice for 100.000 ₫.
        _, second_payload = self.preview_post_payload(reconfirm_res, action="create_invoice")
        created_res = self.client.post(preview_url, second_payload)
        hoa_don = HoaDon.objects.get()
        self.assertRedirects(created_res, reverse("sales:invoice_payment", args=[hoa_don.pk]))
        self.assertEqual(hoa_don.tong_thanh_toan, 100000)
        self.assertEqual(hoa_don.chi_tiet.get().don_gia_da_ghi_nhan, 50000)
        self.assertIsNotNone(Cart.objects.get(pk=cart.pk).converted_at)

    def test_switching_back_to_old_price_from_recalculated_preview_also_reconfirms(self):
        """Regression test (finding 1): changing selection in either direction requires seeing total."""
        self.add(2, book=self.book)
        cart = Cart.objects.get()
        line = cart.lines.get()
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])

        Sach.objects.filter(pk=self.book.pk).update(gia_ban_hien_hanh=50000)
        recalc_res = self.client.post(preview_url, {f"price_{line.pk}": "50000"})
        self.assertContains(recalc_res, "100.000 ₫")

        # Switch back to "old" (80.000 ₫) and press "Lập hóa đơn" directly.
        _, back_payload = self.preview_post_payload(
            recalc_res,
            action="create_invoice",
            price_overrides={line.pk: "old"},
        )
        reconfirm_res = self.client.post(preview_url, back_payload)
        self.assertEqual(reconfirm_res.status_code, 200)
        self.assertContains(reconfirm_res, "80.000 ₫")
        self.assertEqual(reconfirm_res.context["rows"][0]["selected_choice"], "old")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)

        # Submitting again creates invoice for 80.000 ₫.
        _, confirm_payload = self.preview_post_payload(reconfirm_res, action="create_invoice")
        self.client.post(preview_url, confirm_payload)
        hoa_don = HoaDon.objects.get()
        self.assertEqual(hoa_don.tong_thanh_toan, 80000)
        self.assertEqual(hoa_don.chi_tiet.get().don_gia_da_ghi_nhan, 40000)

    def test_preview_shows_current_book_title_and_detects_rename_as_stale(self):
        """Regression test (finding 4): preview displays current catalogue title and treats rename as stale."""
        self.add(1, book=self.book)
        cart = Cart.objects.get()
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])

        # Book renamed after being added to cart -> preview must show the current catalogue title.
        Sach.objects.filter(pk=self.book.pk).update(ten_sach="Đắc Nhân Tâm (Ấn bản 2026)")
        preview_res = self.client.get(preview_url)
        self.assertEqual(preview_res.status_code, 200)
        self.assertContains(preview_res, "Đắc Nhân Tâm (Ấn bản 2026)")

        # Book renamed AGAIN after preview was displayed -> stale preview, no invoice created.
        _, stale_payload = self.preview_post_payload(preview_res, action="create_invoice")
        Sach.objects.filter(pk=self.book.pk).update(ten_sach="Đắc Nhân Tâm (Bản đặc biệt)")

        stale_res = self.client.post(preview_url, stale_payload)
        self.assertEqual(stale_res.status_code, 200)
        self.assertContains(stale_res, "đã thay đổi")
        self.assertContains(stale_res, "Đắc Nhân Tâm (Bản đặc biệt)")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)

        # Submitting the refreshed preview creates invoice with the exact displayed title.
        _, fresh_payload = self.preview_post_payload(stale_res, action="create_invoice")
        created_res = self.client.post(preview_url, fresh_payload)
        hoa_don = HoaDon.objects.get()
        self.assertRedirects(created_res, reverse("sales:invoice_payment", args=[hoa_don.pk]))
        self.assertEqual(
            ChiTietHoaDon.objects.get(hoa_don=hoa_don).ten_sach_da_ghi_nhan,
            "Đắc Nhân Tâm (Bản đặc biệt)",
        )

    def test_source_id_does_not_collide_with_numeric_id_and_conflict_keeps_cart(self):
        """Regression test (finding 3): numeric source ids never collide, and an unrelated
        source-id collision reports an error and keeps the cart open instead of closing it."""
        self.add(2, book=self.book)
        cart1 = Cart.objects.get()

        # Unrelated invoice by another cashier already holds plain numeric ma_gio_hang = str(cart1.pk).
        unrelated_numeric = services.lap_hoa_don(
            nguoi_lap=self.other,
            ma_gio_hang=str(cart1.pk),
            dong_hang=[services.DongHoaDon(self.book2.pk, 1, 60000)],
        )

        # Cart 1 checks out cleanly with its own prefixed source id.
        preview1_url = reverse("sales:invoice_preview", args=[cart1.pk])
        preview1_res = self.client.get(preview1_url)
        _, payload1 = self.preview_post_payload(preview1_res, action="create_invoice")
        res1 = self.client.post(preview1_url, payload1)
        own_invoice = HoaDon.objects.get(ma_gio_hang=cart1.invoice_source_id)
        self.assertNotEqual(own_invoice.pk, unrelated_numeric.pk)
        self.assertEqual(own_invoice.nguoi_lap_id, self.cashier.pk)
        self.assertEqual(own_invoice.tong_thanh_toan, 80000)
        self.assertRedirects(res1, reverse("sales:invoice_payment", args=[own_invoice.pk]))
        self.assertIsNotNone(Cart.objects.get(pk=cart1.pk).converted_at)

        # Genuine resubmit still leads to cart 1's own invoice.
        self.assertRedirects(
            self.client.post(preview1_url, payload1),
            reverse("sales:invoice_payment", args=[own_invoice.pk]),
        )
        self.assertEqual(HoaDon.objects.count(), 2)

        # Even if an unrelated invoice already occupies POS-CART-<cart2.pk>, cart2 stays open!
        self.add(1, book=self.book2)
        cart2 = Cart.objects.filter(converted_at__isnull=True).get()
        unrelated_prefixed = services.lap_hoa_don(
            nguoi_lap=self.other,
            ma_gio_hang=cart2.invoice_source_id,
            dong_hang=[services.DongHoaDon(self.book.pk, 1, 40000)],
        )

        preview2_url = reverse("sales:invoice_preview", args=[cart2.pk])
        preview2_res = self.client.get(preview2_url)
        _, payload2 = self.preview_post_payload(preview2_res, action="create_invoice")
        conflict_res = self.client.post(preview2_url, payload2)
        self.assertEqual(conflict_res.status_code, 200)
        self.assertContains(conflict_res, "Không thể lập hóa đơn")
        self.assertNotContains(conflict_res, unrelated_prefixed.ma_hoa_don)
        self.assertIsNone(Cart.objects.get(pk=cart2.pk).converted_at)
        self.assertEqual(HoaDon.objects.count(), 3)

    def test_stale_price_or_tampered_price_blocks_invoice_and_refreshes_preview(self):
        self.add(2)
        cart = Cart.objects.get()
        line = cart.lines.get()
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])

        preview_res = self.client.get(preview_url)
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")
        Sach.objects.filter(pk=self.book.pk).update(gia_ban_hien_hanh=50000)

        stale_res = self.client.post(preview_url, payload)
        self.assertEqual(stale_res.status_code, 200)
        self.assertContains(stale_res, "vừa thay đổi")
        self.assertContains(stale_res, "50.000 ₫")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)

        _, payload_old = self.preview_post_payload(
            stale_res, action="create_invoice", price_overrides={line.pk: "old"}
        )
        _, payload_mid = self.preview_post_payload(
            stale_res, action="create_invoice", price_overrides={line.pk: "50000"}
        )
        Sach.objects.filter(pk=self.book.pk).update(gia_ban_hien_hanh=55000)

        for label, bad_payload in (("old_after_second_change", payload_old), ("stale_new_price", payload_mid)):
            with self.subTest(case=label):
                res = self.client.post(preview_url, bad_payload)
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "vừa thay đổi")
                self.assertContains(res, "55.000 ₫")
                self.assertEqual(HoaDon.objects.count(), 0)

        fresh_res = self.client.get(preview_url)
        _, tampered = self.preview_post_payload(
            fresh_res, action="create_invoice", price_overrides={line.pk: "1000"}
        )
        tampered_res = self.client.post(preview_url, tampered)
        self.assertEqual(tampered_res.status_code, 200)
        self.assertContains(tampered_res, "không còn hợp lệ")
        self.assertEqual(HoaDon.objects.count(), 0)

    def test_cart_modified_since_preview_blocks_invoice_and_refreshes_preview(self):
        customer = KhachHang.objects.create(ho_ten="Lê Thị Cúc", so_dien_thoai="0902223344")
        self.add(2, book=self.book)
        self.add(1, book=self.book2)
        cart = Cart.objects.get()
        line1 = cart.lines.get(book=self.book)
        line2 = cart.lines.get(book=self.book2)
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])
        manage_url = reverse("sales:manage_cart", args=[cart.pk])

        admin_client = Client()
        admin_client.force_login(self.admin)

        preview_res = self.client.get(preview_url)
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")
        admin_client.post(manage_url, {"action": "quantity", "line": line1.pk, "quantity": 4})

        res = self.client.post(preview_url, payload)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "đã thay đổi")
        self.assertContains(res, "220.000 ₫")
        self.assertEqual(HoaDon.objects.count(), 0)

        preview_res2 = self.client.get(preview_url)
        _, payload2 = self.preview_post_payload(preview_res2, action="create_invoice")
        admin_client.post(manage_url, {"action": "remove", "line": line2.pk, "confirmed": "1"})

        res2 = self.client.post(preview_url, payload2)
        self.assertEqual(res2.status_code, 200)
        self.assertContains(res2, "đã thay đổi")
        self.assertContains(res2, "160.000 ₫")
        self.assertNotContains(res2, self.book2.ten_sach)
        self.assertEqual(HoaDon.objects.count(), 0)

        preview_res3 = self.client.get(preview_url)
        _, payload3 = self.preview_post_payload(preview_res3, action="create_invoice")
        self.post_pos({"action": "choose_customer", "customer": customer.pk})

        res3 = self.client.post(preview_url, payload3)
        self.assertEqual(res3.status_code, 200)
        self.assertContains(res3, "đã thay đổi")
        self.assertContains(res3, customer.ho_ten)
        self.assertEqual(HoaDon.objects.count(), 0)

        preview_res4 = self.client.get(preview_url)
        _, payload4 = self.preview_post_payload(preview_res4, action="create_invoice")
        payload4.pop("cart_state")
        res4 = self.client.post(preview_url, payload4)
        self.assertEqual(res4.status_code, 200)
        self.assertContains(res4, "đã thay đổi")
        self.assertEqual(HoaDon.objects.count(), 0)

        preview_res5 = self.client.get(preview_url)
        _, payload5 = self.preview_post_payload(preview_res5, action="create_invoice")
        admin_client.post(manage_url, {"action": "clear", "confirmed": "1"})
        res5 = self.client.post(preview_url, payload5, follow=True)
        self.assertRedirects(res5, self.url)
        self.assertContains(res5, "Cần thêm ít nhất một sách")
        self.assertEqual(HoaDon.objects.count(), 0)

    def test_retail_customer_and_empty_invoice_note_snapshot(self):
        _configure_store(invoice_note="", revision=2)
        self.add(1)
        cart = Cart.objects.get()
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])
        preview_res = self.client.get(preview_url)
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")
        self.client.post(preview_url, payload)
        hoa_don = HoaDon.objects.get()
        self.assertIsNone(hoa_don.khach_hang_id)
        self.assertIsNone(hoa_don.tham_so_diem_da_chot)
        self.assertEqual(
            hoa_don.thong_tin_mau_in_da_ghi_nhan,
            "Nhà sách A\n12 Đường Sách\n0123456789",
        )

    def test_atomicity_double_submit_next_sale_and_immutable_converted_cart(self):
        self.add(2)
        cart = Cart.objects.get()
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])
        manage_url = reverse("sales:manage_cart", args=[cart.pk])
        preview_res = self.client.get(preview_url)
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")

        with mock.patch.object(Cart, "save", side_effect=DatabaseError("db fail")):
            with self.assertLogs("apps.sales.pos_views", level="ERROR"):
                err_res = self.client.post(preview_url, payload)
        self.assertEqual(err_res.status_code, 200)
        self.assertContains(err_res, "Chưa lập được hóa đơn")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)

        res1 = self.client.post(preview_url, payload)
        hoa_don = HoaDon.objects.get()
        payment_url = reverse("sales:invoice_payment", args=[hoa_don.pk])
        self.assertRedirects(res1, payment_url)

        res2 = self.client.post(preview_url, payload)
        self.assertRedirects(res2, payment_url)
        self.assertEqual(HoaDon.objects.count(), 1)

        res3 = self.client.get(preview_url)
        self.assertRedirects(res3, payment_url)

        services.ghi_nhan_thanh_toan(
            ma_hoa_don=hoa_don.pk,
            nguoi_thuc_hien=self.cashier,
            phuong_thuc="TIEN_MAT",
            so_tien_khach_tra=80000,
        )
        self.assertRedirects(
            self.client.post(preview_url, payload),
            reverse("sales:invoice_detail", args=[hoa_don.pk]),
        )

        admin_client = Client()
        admin_client.force_login(self.admin)
        self.assertEqual(admin_client.get(manage_url).status_code, 404)
        self.assertEqual(
            admin_client.post(manage_url, {"action": "clear", "confirmed": "1"}).status_code,
            404,
        )
        self.assertNotContains(admin_client.get(reverse("sales:cart_list")), f"Giỏ #{cart.pk}")

        _configure_store(name="Nhà sách Mới", amount_per_point=20000, revision=2)
        pos_res = self.client.get(self.url)
        self.assertIsNone(pos_res.context["cart"])
        self.assertContains(pos_res, "Giỏ hàng chưa có sách")

        self.assertRedirects(self.add(1, book=self.book2), self.url)
        self.assertEqual(Cart.objects.count(), 2)
        new_cart = Cart.objects.filter(converted_at__isnull=True).get()
        self.assertNotEqual(new_cart.pk, cart.pk)
        self.assertEqual(new_cart.config_snapshot["amount_per_point"], 20000)

    def test_lap_hoa_don_business_errors_keep_cart(self):
        customer = KhachHang.objects.create(ho_ten="Phạm Văn Dũng", so_dien_thoai="0903334455")
        self.add(2)
        self.post_pos({"action": "choose_customer", "customer": customer.pk})
        cart = Cart.objects.get()
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])
        preview_res = self.client.get(preview_url)
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")

        TonKho.objects.filter(sach=self.book).update(so_luong_ton=1)
        res_stock = self.client.post(preview_url, payload, follow=True)
        self.assertRedirects(res_stock, self.url)
        self.assertContains(res_stock, "Không đủ tồn kho")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)
        TonKho.objects.filter(sach=self.book).update(so_luong_ton=10)

        Sach.objects.filter(pk=self.book.pk).update(trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH)
        res_stopped = self.client.post(preview_url, payload, follow=True)
        self.assertRedirects(res_stopped, self.url)
        self.assertContains(res_stopped, "đã ngừng kinh doanh")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)
        Sach.objects.filter(pk=self.book.pk).update(trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH)

        KhachHang.objects.filter(pk=customer.pk).update(trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG)
        res_inactive = self.client.post(preview_url, payload, follow=True)
        self.assertRedirects(res_inactive, self.url)
        self.assertContains(res_inactive, "đã ngừng hoạt động")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)
        KhachHang.objects.filter(pk=customer.pk).update(trang_thai=TrangThaiKhachHang.DANG_HOAT_DONG)

        with mock.patch(
            "apps.sales.services.lap_hoa_don",
            side_effect=services.HeThongDangBanError(),
        ):
            res_busy = self.client.post(preview_url, payload)
        self.assertEqual(res_busy.status_code, 200)
        self.assertContains(res_busy, "Hệ thống đang bận")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)


class POSSessionCleanupAndUIAndQueryTests(POSBaseTestCase):
    def test_logout_and_expired_session_remove_only_open_carts(self):
        self.add(1)
        converted = Cart.objects.get()
        preview_res = self.client.get(reverse("sales:invoice_preview", args=[converted.pk]))
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")
        self.client.post(reverse("sales:invoice_preview", args=[converted.pk]), payload)

        self.add(1, book=self.book2)
        open_cart = Cart.objects.filter(converted_at__isnull=True).get()
        self.assertRedirects(self.client.post(reverse("logout")), reverse("login"))

        self.assertFalse(Cart.objects.filter(pk=open_cart.pk).exists())
        converted.refresh_from_db()
        self.assertIsNone(converted.session_id)

        self.client.force_login(self.cashier)
        self.add(1)
        open2 = Cart.objects.filter(converted_at__isnull=True).get()
        converted2 = Cart.objects.create(
            owner=self.cashier,
            session=open2.session,
            config_snapshot=open2.config_snapshot,
            converted_at=timezone.now(),
        )
        Session.objects.filter(pk=open2.session_id).update(
            expire_date=timezone.now() - timedelta(minutes=1)
        )
        call_command("clearsessions", stdout=StringIO())

        self.assertFalse(Cart.objects.filter(pk=open2.pk).exists())
        converted2.refresh_from_db()
        self.assertIsNone(converted2.session_id)

    def test_templates_follow_ui_rules_no_inline_js_and_mobile_card_tables(self):
        self.add(2)
        cart = Cart.objects.get()

        pos_res = self.client.get(self.url)
        self.assertNotContains(pos_res, "onsubmit=")
        self.assertNotContains(pos_res, "window.confirm")
        self.assertContains(pos_res, "list-table--cards")
        self.assertContains(pos_res, 'role="table"')
        self.assertContains(pos_res, "80.000 ₫")
        self.assertContains(pos_res, "inline-disclosure")

        preview_res = self.client.get(reverse("sales:invoice_preview", args=[cart.pk]))
        self.assertNotContains(preview_res, "onsubmit=")
        self.assertContains(preview_res, "list-table--cards")
        self.assertContains(preview_res, "80.000 ₫")

        admin_client = Client()
        admin_client.force_login(self.admin)
        list_res = admin_client.get(reverse("sales:cart_list"))
        self.assertContains(list_res, "list-table--cards")
        self.assertContains(list_res, "80.000 ₫")

    def test_pos_search_forms_avoid_ui_form_flex_conflict(self):
        """Regression test (finding 5): POS search bars must not combine .ui-form and .pos-search."""
        pos_res = self.client.get(self.url)
        html = pos_res.content.decode("utf-8")
        self.assertIsNone(
            re.search(r'class="[^"]*\bui-form\b[^"]*\bpos-search\b[^"]*"', html)
        )
        self.assertIsNone(
            re.search(r'class="[^"]*\bpos-search\b[^"]*\bui-form\b[^"]*"', html)
        )
        self.assertContains(pos_res, 'class="pos-search-form"', count=2)
        self.assertContains(pos_res, 'class="pos-search"', count=2)

        pos_css = (settings.BASE_DIR / "static" / "css" / "pos.css").read_text(encoding="utf-8")
        search_rule = re.search(r"\.pos-search\s*\{([^}]*)\}", pos_css)
        self.assertIsNotNone(search_rule)
        self.assertIn("flex-direction: row", search_rule.group(1))
        self.assertIn("align-items: flex-end", search_rule.group(1))
        mobile_block = pos_css.split("@media (max-width: 639.98px)", 1)[1]
        self.assertIn("flex-direction: column", mobile_block)
        self.assertIn("flex: 0 0 auto", mobile_block)

        settings_css = (settings.BASE_DIR / "static" / "css" / "store-settings.css").read_text(
            encoding="utf-8"
        )
        self.assertNotRegex(settings_css, r"\.store-settings\s*,")

    def test_no_n_plus_one_queries_on_pos_cart_list_and_preview(self):
        extra_books = []
        for idx in range(1, 9):
            book = Sach.objects.create(
                ma_sach=f"SQ{idx}",
                isbn=f"97860420000{idx:02d}",
                ten_sach=f"Sách Query {idx}",
                nam_xuat_ban=2025,
                gia_ban_hien_hanh=30000 + idx * 1000,
                nha_xuat_ban=self.publisher,
            )
            TonKho.objects.filter(sach=book).update(so_luong_ton=10)
            extra_books.append(book)

        self.add(1, book=extra_books[0])
        cart = Cart.objects.get()
        with self.assertNumQueries(8 + 3):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        with self.assertNumQueries(5 + 3):
            self.assertEqual(
                self.client.get(reverse("sales:invoice_preview", args=[cart.pk])).status_code,
                200,
            )

        for book in extra_books[1:]:
            self.add(1, book=book)
        with self.assertNumQueries(8 + 3):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        with self.assertNumQueries(5 + 3):
            self.assertEqual(
                self.client.get(reverse("sales:invoice_preview", args=[cart.pk])).status_code,
                200,
            )

        admin_client = Client()
        admin_client.force_login(self.admin)
        with self.assertNumQueries(5 + 3):
            self.assertEqual(admin_client.get(reverse("sales:cart_list")).status_code, 200)

        for idx in range(5):
            u = User.objects.create_user(username=f"q_cashier_{idx}", password=PASSWORD)
            u.groups.add(Group.objects.get(name=SALES))
            c = Client()
            c.force_login(u)
            self.add(1, book=extra_books[idx], client=c)
            self.add(2, book=extra_books[idx + 1], client=c)

        with self.assertNumQueries(5 + 3):
            res = admin_client.get(reverse("sales:cart_list"))
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.context["carts"].paginator.count, 6)


@skipUnless(connection.vendor == "sqlite", "Kiểm thử khóa đặc thù SQLite")
class POSConcurrencyTests(SQLiteNhieuLuongMixin, TransactionTestCase):
    """Kiểm thử đồng thời nhiều thu ngân trên SQLite dạng file (NFR-REL-02/03)."""

    def setUp(self):
        _configure_store()
        self.publisher = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB_C", ten_nha_xuat_ban="NXB Đồng Thời"
        )
        self.book = Sach.objects.create(
            ma_sach="SC01",
            isbn="9786043000001",
            ten_sach="Sách Đồng Thời",
            nam_xuat_ban=2026,
            gia_ban_hien_hanh=50000,
            nha_xuat_ban=self.publisher,
        )
        TonKho.objects.filter(sach=self.book).update(so_luong_ton=100)
        self.sales_group = Group.objects.get(name=SALES)

    def _create_cashier_with_session(self, username: str) -> tuple[User, Session]:
        user = User.objects.create_user(username=username, password=PASSWORD)
        user.groups.add(self.sales_group)
        session = Session.objects.create(
            session_key=f"sess_{username}",
            session_data="",
            expire_date=timezone.now() + timedelta(hours=1),
        )
        return user, session

    def _create_open_cart(self, user: User, session: Session, quantity: int = 1) -> tuple[Cart, CartLine, str]:
        config = StoreConfig.objects.get(pk=1)
        cart = Cart.objects.create(
            owner=user,
            session=session,
            config_snapshot=config.sales_snapshot(),
        )
        line = cart.lines.create(
            book=self.book,
            book_title=self.book.ten_sach,
            quantity=quantity,
            unit_price=self.book.gia_ban_hien_hanh,
        )
        token = pos_services.compute_cart_state_token(cart, [line])
        return cart, line, token

    def test_concurrent_cashiers_checkout_create_distinct_invoices(self):
        jobs = []
        for idx in range(6):
            user, session = self._create_cashier_with_session(f"cc_cashier_{idx}")
            cart, line, token = self._create_open_cart(user, session, quantity=2)
            jobs.append((cart.pk, user, session.pk, token, line.pk))

        self.chuyen_sang_file()
        results = self.chay_song_song(
            [
                lambda j=job: pos_services.chuyen_gio_hang_thanh_hoa_don(
                    cart_id=j[0],
                    user=j[1],
                    session_key=j[2],
                    expected_cart_state=j[3],
                    submitted_prices={j[4]: "old"},
                    seen_current_prices={j[4]: "50000"},
                )
                for job in jobs
            ]
        )

        errors = [r for r in results if isinstance(r, Exception)]
        self.assertEqual(errors, [])
        self.assertTrue(all(r.created for r in results))
        codes = {r.hoa_don.ma_hoa_don for r in results}
        self.assertEqual(len(codes), 6)

        counts = self.tren_file(
            lambda: (
                HoaDon.objects.count(),
                Cart.objects.filter(converted_at__isnull=False).count(),
            )
        )
        self.assertEqual(counts, (6, 6))

    def test_concurrent_same_cart_checkout_creates_single_invoice(self):
        user, session = self._create_cashier_with_session("dup_cashier")
        cart, line, token = self._create_open_cart(user, session, quantity=2)

        self.chuyen_sang_file()
        results = self.chay_song_song(
            [
                lambda: pos_services.chuyen_gio_hang_thanh_hoa_don(
                    cart_id=cart.pk,
                    user=user,
                    session_key=session.pk,
                    expected_cart_state=token,
                    submitted_prices={line.pk: "old"},
                    seen_current_prices={line.pk: "50000"},
                )
                for _ in range(4)
            ]
        )

        errors = [r for r in results if isinstance(r, Exception)]
        self.assertEqual(errors, [])
        created_count = sum(1 for r in results if r.created)
        self.assertEqual(created_count, 1)
        invoice_ids = {r.hoa_don.pk for r in results}
        self.assertEqual(len(invoice_ids), 1)

        counts = self.tren_file(
            lambda: (
                HoaDon.objects.count(),
                Cart.objects.filter(pk=cart.pk, converted_at__isnull=False).count(),
            )
        )
        self.assertEqual(counts, (1, 1))

    def test_concurrent_cart_mutations_never_fail_with_database_locked(self):
        cashiers = [self._create_cashier_with_session(f"mut_cashier_{idx}") for idx in range(6)]
        self.chuyen_sang_file()

        results = self.chay_song_song(
            [
                lambda u=user, s=session: pos_services.thuc_hien_thao_tac_gio(
                    user=u,
                    session_key=s.pk,
                    action="add",
                    data={"book": self.book.pk, "quantity": "3", "cart_id": ""},
                )
                for user, session in cashiers
            ]
        )

        errors = [r for r in results if isinstance(r, Exception)]
        self.assertEqual(errors, [])
        self.assertTrue(all(r[0] == "redirect" for r in results))

        state = self.tren_file(
            lambda: (
                Cart.objects.count(),
                list(CartLine.objects.values_list("quantity", flat=True)),
            )
        )
        self.assertEqual(state, (6, [3] * 6))
