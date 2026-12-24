"""Tests cho bán hàng tại quầy (CN15), quản lý giỏ mở, xem trước & lập hóa đơn (CN14/CN16)."""

from datetime import time, timedelta
from io import StringIO
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.db import DatabaseError, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.models import NhaXuatBan, Sach, TrangThaiKinhDoanh
from apps.common.sqlite_threads import SQLiteNhieuLuongMixin
from apps.customers.models import KhachHang, LichSuDiem, TrangThaiKhachHang
from apps.inventory.models import TonKho
from apps.store_config.models import StoreConfig

from . import pos_services, services
from .models import Cart, CartLine, HoaDon, ThanhToan, TrangThaiThanhToan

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

    def add(self, quantity=1, book=None, client=None):
        c = client or self.client
        return c.post(
            self.url,
            {"action": "add", "book": (book or self.book).pk, "quantity": quantity},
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

        # Admin sees active cart in list and can open manage page.
        list_res = admin_client.get(reverse("sales:cart_list"))
        self.assertEqual(list_res.status_code, 200)
        self.assertContains(list_res, f"Giỏ #{cart.pk}")
        self.assertContains(list_res, "80.000 ₫")

        manage_res = admin_client.get(manage_url)
        self.assertContains(manage_res, self.book.ten_sach)
        self.assertNotContains(manage_res, "Chuyển lập hóa đơn")

        # Forbidden actions for Admin on manage_cart.
        for forbidden_action in ("checkout", "add", "choose_customer", "create_customer", "retail"):
            with self.subTest(action=forbidden_action):
                self.assertEqual(
                    admin_client.post(manage_url, {"action": forbidden_action}).status_code,
                    403,
                )

        # Admin removes a line with confirmation; without confirmation is refused.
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
        self.assertEqual(coworker.post(reverse("sales:invoice_preview", args=[cart.pk]), {"action": "create_invoice"}).status_code, 404)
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
        # First browser cannot preview second session's cart.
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

        # Admin+Sales sees pos active on cart_list & manage_cart too.
        lead = Client()
        lead.force_login(self.admin_sales)
        self.assertEqual(_active_nav_slugs(lead.get(reverse("sales:pos"))), ["pos"])
        self.assertEqual(_active_nav_slugs(lead.get(reverse("sales:cart_list"))), ["pos"])
        self.assertEqual(
            _active_nav_slugs(lead.get(reverse("sales:manage_cart", args=[cart.pk]))),
            ["pos"],
        )
        self.assertEqual(_active_nav_slugs(lead.get(reverse("store_settings"))), ["store-settings"])

        # Invoice pages still highlight "invoices".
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
        self.assertContains(self.client.post(self.url, {"action": "checkout"}), "Cần thêm ít nhất một sách")
        self.assertContains(self.add(0), "Số lượng phải lớn hơn 0")
        self.assertFalse(Cart.objects.exists())

        self.add(1)
        line = Cart.objects.get().lines.get()
        response = self.client.post(self.url, {"action": "remove", "line": line.pk})
        self.assertContains(response, "Vui lòng xác nhận")
        self.assertRedirects(
            self.client.post(self.url, {"action": "remove", "line": line.pk, "confirmed": "1"}),
            self.url,
        )
        self.assertFalse(Cart.objects.get().lines.exists())

        self.add(1)
        response = self.client.post(self.url, {"action": "clear"})
        self.assertContains(response, "Vui lòng xác nhận")
        self.assertRedirects(
            self.client.post(self.url, {"action": "clear", "confirmed": "1"}),
            self.url,
        )
        self.assertFalse(Cart.objects.get().lines.exists())

    def test_create_choose_retail_customer_and_keep_input_on_error(self):
        self.add(1)
        # Invalid customer creation keeps input and leaves form open.
        bad_res = self.client.post(
            self.url,
            {
                "action": "create_customer",
                "ho_ten": "Trần Văn Bình",
                "so_dien_thoai": "123",
                "email": "bad-email",
            },
        )
        self.assertEqual(bad_res.status_code, 200)
        self.assertTrue(bad_res.context["show_customer_form"])
        self.assertContains(bad_res, 'value="Trần Văn Bình"')
        self.assertContains(bad_res, 'value="123"')

        # Valid customer creation assigns it to cart.
        response = self.client.post(
            self.url,
            {
                "action": "create_customer",
                "ho_ten": "Nguyễn Văn An",
                "so_dien_thoai": "0987654321",
                "email": "",
            },
        )
        self.assertRedirects(response, self.url)
        cart = Cart.objects.get()
        self.assertEqual(cart.customer.ho_ten, "Nguyễn Văn An")

        # Deactivated customer cannot be chosen.
        inactive = KhachHang.objects.create(
            ho_ten="Khách ngừng",
            so_dien_thoai="0901234567",
            trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG,
        )
        self.assertContains(
            self.client.post(self.url, {"action": "choose_customer", "customer": inactive.pk}),
            "Hồ sơ khách hàng đã ngừng hoạt động",
        )
        self.assertEqual(Cart.objects.get().customer_id, cart.customer_id)

        # Switch back to retail customer.
        self.assertRedirects(self.client.post(self.url, {"action": "retail"}), self.url)
        self.assertIsNone(Cart.objects.get().customer_id)

        # Choose active customer.
        active = KhachHang.objects.create(ho_ten="Đào Thị Bình", so_dien_thoai="0912345678")
        self.assertRedirects(
            self.client.post(self.url, {"action": "choose_customer", "customer": active.pk}),
            self.url,
        )
        self.assertEqual(Cart.objects.get().customer_id, active.pk)

        # If chosen customer is later deactivated, POS reports it and blocks checkout.
        KhachHang.objects.filter(pk=active.pk).update(trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG)
        self.assertContains(self.client.get(self.url), "Khách hàng đã ngừng hoạt động")
        self.assertContains(
            self.client.post(self.url, {"action": "checkout"}),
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
            self.client.post(self.url, {"action": "quantity", "line": line.pk, "quantity": 3}),
            "đã ngừng kinh doanh",
        )
        self.assertContains(
            self.client.post(self.url, {"action": "checkout"}),
            "đã ngừng kinh doanh",
        )
        self.assertEqual(CartLine.objects.get(pk=line.pk).quantity, 2)

    def test_store_not_configured_refuses_actions_and_links_admin_sales(self):
        StoreConfig.objects.filter(pk=1).update(revision=0)

        # Sales-only sees warning, NOT settings link.
        sales_res = self.client.get(self.url)
        self.assertEqual(sales_res.status_code, 200)
        self.assertContains(sales_res, "Cửa hàng chưa được cấu hình")
        self.assertNotContains(sales_res, reverse("store_settings"))

        # First cart actions are refused cleanly without creating cart or customer.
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
                res = self.client.post(self.url, payload)
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "Cửa hàng chưa được cấu hình")
        self.assertFalse(Cart.objects.exists())
        self.assertFalse(KhachHang.objects.filter(so_dien_thoai="0909999999").exists())

        # Admin+Sales sees link to store settings page.
        lead = Client()
        lead.force_login(self.admin_sales)
        lead_res = lead.get(self.url)
        self.assertEqual(lead_res.status_code, 200)
        self.assertContains(lead_res, "Cửa hàng chưa được cấu hình")
        self.assertContains(lead_res, reverse("store_settings"))

        # Even if StoreConfig row is missing completely, never 500.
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

        # Book search without Vietnamese accents.
        res = self.client.get(self.url, {"book_q": "dac nhan"})
        self.assertContains(res, "Đắc Nhân Tâm")
        self.assertNotContains(res, "Lập Trình Python")
        self.assertNotContains(res, "Đắc Nhân Tâm Ngừng Bán")

        # Book search by ISBN and code.
        self.assertContains(self.client.get(self.url, {"book_q": "9786041000002"}), "Lập Trình Python")
        self.assertContains(self.client.get(self.url, {"book_q": "s2"}), "Lập Trình Python")

        # Customer search without Vietnamese accents and by spaced phone.
        res = self.client.get(self.url, {"customer_q": "dao thi bich"})
        self.assertContains(res, "Đào Thị Bích Ngọc")
        self.assertNotContains(res, "Đào Văn Ngừng")

        res_phone = self.client.get(self.url, {"customer_q": "0905 111 222"})
        self.assertContains(res_phone, "Đào Thị Bích Ngọc")

    def test_bad_inputs_never_500_and_quantity_input_preserved_on_error(self):
        self.add(1)
        cart = Cart.objects.get()
        line = cart.lines.get()

        # Huge cart IDs -> 404.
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

        # Bad page params on POS and cart_list -> 200.
        for bad_page in ("abc", "-1", "0", "99999999999999999999", "9" * 5000):
            with self.subTest(page=bad_page[:20]):
                self.assertEqual(self.client.get(self.url, {"page": bad_page}).status_code, 200)
                self.assertEqual(
                    admin_client.get(reverse("sales:cart_list"), {"page": bad_page}).status_code,
                    200,
                )

        # Bad POST payloads on POS -> 200 with message, never 500.
        bad_posts = [
            {},
            {"action": "unknown"},
            {"action": "add", "book": self.book.pk, "quantity": "abc"},
            {"action": "add", "book": self.book.pk, "quantity": "-5"},
            {"action": "add", "book": self.book.pk, "quantity": "9" * 5000},
            {"action": "add", "book": "KHONG_TON_TAI", "quantity": "1"},
            {"action": "add", "book": "S1\x00bad", "quantity": "1"},
            {"action": "quantity", "line": "abc", "quantity": "1"},
            {"action": "quantity", "line": "9" * 40, "quantity": "1"},
            {"action": "quantity", "line": "999999", "quantity": "1"},
            {"action": "quantity", "line": str(line.pk), "quantity": "0"},
            {"action": "remove", "line": "not-an-id", "confirmed": "1"},
            {"action": "choose_customer", "customer": "KH_BAD\x00"},
            {"action": "choose_customer", "customer": "KH_NOPE"},
        ]
        for payload in bad_posts:
            with self.subTest(payload=str(payload)[:80]):
                res = self.client.post(self.url, payload)
                self.assertEqual(res.status_code, 200)
                self.assertTrue(res.context["errors"])

        # Quantity input keeps submitted value on error.
        res = self.client.post(self.url, {"action": "quantity", "line": line.pk, "quantity": "99"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'value="99"')

    def test_large_unpayable_or_uninvoiceable_totals_refused(self):
        expensive = Sach.objects.create(
            ma_sach="S_BIG",
            isbn="9786041000088",
            ten_sach="Sách Siêu Đắt",
            nam_xuat_ban=2026,
            gia_ban_hien_hanh=600_000_000_000_000,  # 600 trillion (fits in 15 digits alone)
            nha_xuat_ban=self.publisher,
        )
        TonKho.objects.filter(sach=expensive).update(so_luong_ton=10)

        # Adding 2 copies = 1.2 quadrillion (> 999_999_999_999_999 payment form max) -> refused.
        res = self.add(2, book=expensive)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "vượt mức tối đa")
        self.assertFalse(Cart.objects.exists())

        # Adding 1 copy succeeds (600 trillion <= 999_999_999_999_999).
        self.assertRedirects(self.add(1, book=expensive), self.url)
        # Adding 1 more exceeds total -> refused, quantity stays 1.
        res2 = self.add(1, book=expensive)
        self.assertEqual(res2.status_code, 200)
        self.assertContains(res2, "vượt mức tối đa")
        cart = Cart.objects.get()
        line = cart.lines.get()
        self.assertEqual(line.quantity, 1)

        # If book price increases above MAX_CART_TOTAL and cashier chooses new price at preview -> refused.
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
            self.client.post(self.url, {"action": "choose_customer", "customer": customer.pk}),
            self.url,
        )
        cart = Cart.objects.get()
        # Change store config AFTER cart creation -> invoice must keep cart's snapshot!
        _configure_store(name="Nhà sách Mới", amount_per_point=5000, revision=2)

        preview_url = reverse("sales:invoice_preview", args=[cart.pk])
        self.assertRedirects(self.client.post(self.url, {"action": "checkout"}), preview_url)

        preview_res = self.client.get(preview_url)
        self.assertContains(preview_res, "80.000 ₫")
        self.assertContains(preview_res, customer.ho_ten)

        _, payload = self.preview_post_payload(preview_res, action="create_invoice")
        create_res = self.client.post(preview_url, payload)

        hoa_don = HoaDon.objects.get()
        payment_url = reverse("sales:invoice_payment", args=[hoa_don.pk])
        self.assertRedirects(create_res, payment_url)

        # Verify invoice & cart DB state before payment.
        self.assertEqual(hoa_don.ma_gio_hang, str(cart.pk))
        self.assertEqual(hoa_don.tong_thanh_toan, 80000)
        self.assertEqual(hoa_don.tham_so_diem_da_chot, 10000)
        self.assertEqual(hoa_don.khach_hang_id, customer.pk)
        self.assertEqual(
            hoa_don.thong_tin_mau_in_da_ghi_nhan,
            "Nhà sách A\n12 Đường Sách\n0123456789\nCảm ơn quý khách.",
        )
        self.assertEqual(hoa_don.chi_tiet.get().don_gia_da_ghi_nhan, 40000)
        self.assertEqual(hoa_don.chi_tiet.get().so_luong, 2)
        self.assertEqual(TonKho.objects.get(sach=self.book).so_luong_ton, 10)  # Not reduced yet.
        cart.refresh_from_db()
        self.assertIsNotNone(cart.converted_at)

        # Print view shows snapshot lines.
        print_res = self.client.get(reverse("sales:invoice_print", args=[hoa_don.pk]))
        for text in ("Nhà sách A", "12 Đường Sách", "0123456789", "Cảm ơn quý khách."):
            self.assertContains(print_res, text)

        # Record cash payment -> stock -2, customer +8 points.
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

        # Recalculate preview with new price on book 1, old price on book 2 -> 90.000 + 60.000 = 150.000 ₫.
        recalc_res = self.client.post(
            preview_url,
            {f"price_{line1.pk}": "45000", f"price_{line2.pk}": "old"},
        )
        self.assertEqual(recalc_res.status_code, 200)
        self.assertContains(recalc_res, "150.000 ₫")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertEqual(cart.lines.get(pk=line1.pk).unit_price, 40000)

        # Create invoice keeping those exact selections.
        _, payload = self.preview_post_payload(recalc_res, action="create_invoice")
        create_res = self.client.post(preview_url, payload)
        hoa_don = HoaDon.objects.get()
        self.assertRedirects(create_res, reverse("sales:invoice_payment", args=[hoa_don.pk]))
        self.assertEqual(hoa_don.tong_thanh_toan, 150000)
        prices = dict(hoa_don.chi_tiet.values_list("sach_id", "don_gia_da_ghi_nhan"))
        self.assertEqual(prices, {self.book.pk: 45000, self.book2.pk: 60000})

    def test_stale_price_or_tampered_price_blocks_invoice_and_refreshes_preview(self):
        self.add(2)
        cart = Cart.objects.get()
        line = cart.lines.get()
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])

        # Case 1: Price had NOT changed at preview time, then changes before submit.
        preview_res = self.client.get(preview_url)
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")
        Sach.objects.filter(pk=self.book.pk).update(gia_ban_hien_hanh=50000)

        stale_res = self.client.post(preview_url, payload)
        self.assertEqual(stale_res.status_code, 200)
        self.assertContains(stale_res, "vừa thay đổi")
        self.assertContains(stale_res, "50.000 ₫")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)

        # Case 2: Price changed AGAIN (50000 -> 55000) after refreshed preview, even if cashier chose old or 50000.
        _, payload_old = self.preview_post_payload(stale_res, action="create_invoice", price_overrides={line.pk: "old"})
        _, payload_mid = self.preview_post_payload(stale_res, action="create_invoice", price_overrides={line.pk: "50000"})
        Sach.objects.filter(pk=self.book.pk).update(gia_ban_hien_hanh=55000)

        for label, bad_payload in (("old_after_second_change", payload_old), ("stale_new_price", payload_mid)):
            with self.subTest(case=label):
                res = self.client.post(preview_url, bad_payload)
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, "vừa thay đổi")
                self.assertContains(res, "55.000 ₫")
                self.assertEqual(HoaDon.objects.count(), 0)

        # Case 3: Tampered price (neither cart price 40000 nor current 55000).
        fresh_res = self.client.get(preview_url)
        _, tampered = self.preview_post_payload(fresh_res, action="create_invoice", price_overrides={line.pk: "1000"})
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

        # 1. Admin changes quantity after preview opened.
        preview_res = self.client.get(preview_url)
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")
        admin_client.post(manage_url, {"action": "quantity", "line": line1.pk, "quantity": 4})

        res = self.client.post(preview_url, payload)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Giỏ hàng đã thay đổi")
        self.assertContains(res, "220.000 ₫")  # 4*40000 + 1*60000
        self.assertEqual(HoaDon.objects.count(), 0)

        # 2. Admin removes a line after preview opened.
        preview_res2 = self.client.get(preview_url)
        _, payload2 = self.preview_post_payload(preview_res2, action="create_invoice")
        admin_client.post(manage_url, {"action": "remove", "line": line2.pk, "confirmed": "1"})

        res2 = self.client.post(preview_url, payload2)
        self.assertEqual(res2.status_code, 200)
        self.assertContains(res2, "Giỏ hàng đã thay đổi")
        self.assertContains(res2, "160.000 ₫")
        self.assertNotContains(res2, self.book2.ten_sach)
        self.assertEqual(HoaDon.objects.count(), 0)

        # 3. Customer changed after preview opened.
        preview_res3 = self.client.get(preview_url)
        _, payload3 = self.preview_post_payload(preview_res3, action="create_invoice")
        self.client.post(self.url, {"action": "choose_customer", "customer": customer.pk})

        res3 = self.client.post(preview_url, payload3)
        self.assertEqual(res3.status_code, 200)
        self.assertContains(res3, "Giỏ hàng đã thay đổi")
        self.assertContains(res3, customer.ho_ten)
        self.assertEqual(HoaDon.objects.count(), 0)

        # 4. Missing cart_state token is refused.
        preview_res4 = self.client.get(preview_url)
        _, payload4 = self.preview_post_payload(preview_res4, action="create_invoice")
        payload4.pop("cart_state")
        res4 = self.client.post(preview_url, payload4)
        self.assertEqual(res4.status_code, 200)
        self.assertContains(res4, "Giỏ hàng đã thay đổi")
        self.assertEqual(HoaDon.objects.count(), 0)

        # 5. Admin clears cart completely -> redirects to POS with empty-cart message.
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

        # Failure when saving converted_at rolls back invoice creation too.
        with mock.patch.object(Cart, "save", side_effect=DatabaseError("db fail")):
            with self.assertLogs("apps.sales.pos_views", level="ERROR"):
                err_res = self.client.post(preview_url, payload)
        self.assertEqual(err_res.status_code, 200)
        self.assertContains(err_res, "Chưa lập được hóa đơn")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)

        # Normal submit creates invoice and marks cart converted.
        res1 = self.client.post(preview_url, payload)
        hoa_don = HoaDon.objects.get()
        payment_url = reverse("sales:invoice_payment", args=[hoa_don.pk])
        self.assertRedirects(res1, payment_url)

        # Double-click / resubmit leads to existing invoice, never creates a second one.
        res2 = self.client.post(preview_url, payload)
        self.assertRedirects(res2, payment_url)
        self.assertEqual(HoaDon.objects.count(), 1)

        # GET preview on converted cart also leads to existing invoice.
        res3 = self.client.get(preview_url)
        self.assertRedirects(res3, payment_url)

        # After invoice is paid, resubmitting preview redirects to invoice_detail.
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

        # Converted cart cannot be edited by Admin or seen in open cart list.
        admin_client = Client()
        admin_client.force_login(self.admin)
        self.assertEqual(admin_client.get(manage_url).status_code, 404)
        self.assertEqual(
            admin_client.post(manage_url, {"action": "clear", "confirmed": "1"}).status_code,
            404,
        )
        self.assertNotContains(admin_client.get(reverse("sales:cart_list")), f"Giỏ #{cart.pk}")

        # Next sale starts with a new empty cart capturing updated store config.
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
        self.client.post(self.url, {"action": "choose_customer", "customer": customer.pk})
        cart = Cart.objects.get()
        preview_url = reverse("sales:invoice_preview", args=[cart.pk])
        preview_res = self.client.get(preview_url)
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")

        # 1. Out of stock at checkout time.
        TonKho.objects.filter(sach=self.book).update(so_luong_ton=1)
        res_stock = self.client.post(preview_url, payload, follow=True)
        self.assertRedirects(res_stock, self.url)
        self.assertContains(res_stock, "Không đủ tồn kho")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)
        TonKho.objects.filter(sach=self.book).update(so_luong_ton=10)

        # 2. Book discontinued at checkout time.
        Sach.objects.filter(pk=self.book.pk).update(trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH)
        res_stopped = self.client.post(preview_url, payload, follow=True)
        self.assertRedirects(res_stopped, self.url)
        self.assertContains(res_stopped, "đã ngừng kinh doanh")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)
        Sach.objects.filter(pk=self.book.pk).update(trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH)

        # 3. Customer deactivated at checkout time.
        KhachHang.objects.filter(pk=customer.pk).update(trang_thai=TrangThaiKhachHang.NGUNG_HOAT_DONG)
        res_inactive = self.client.post(preview_url, payload, follow=True)
        self.assertRedirects(res_inactive, self.url)
        self.assertContains(res_inactive, "đã ngừng hoạt động")
        self.assertEqual(HoaDon.objects.count(), 0)
        self.assertIsNone(Cart.objects.get(pk=cart.pk).converted_at)
        KhachHang.objects.filter(pk=customer.pk).update(trang_thai=TrangThaiKhachHang.DANG_HOAT_DONG)

        # 4. System busy (HeThongDangBanError).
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
        # 1. Logout removes open cart, keeps converted cart.
        self.add(1)
        converted = Cart.objects.get()
        preview_res = self.client.get(reverse("sales:invoice_preview", args=[converted.pk]))
        _, payload = self.preview_post_payload(preview_res, action="create_invoice")
        self.client.post(reverse("sales:invoice_preview", args=[converted.pk]), payload)

        # Open a new cart in the same session, then log out.
        self.add(1, book=self.book2)
        open_cart = Cart.objects.filter(converted_at__isnull=True).get()
        self.assertRedirects(self.client.post(reverse("logout")), reverse("login"))

        self.assertFalse(Cart.objects.filter(pk=open_cart.pk).exists())
        converted.refresh_from_db()
        self.assertIsNone(converted.session_id)

        # 2. Expired session cleanup via clearsessions removes open cart, keeps converted cart.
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

        # Measure POS & preview with 1 line.
        self.add(1, book=extra_books[0])
        cart = Cart.objects.get()
        with self.assertNumQueries(8):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        with self.assertNumQueries(5):
            self.assertEqual(
                self.client.get(reverse("sales:invoice_preview", args=[cart.pk])).status_code,
                200,
            )

        # Add 7 more lines -> exact same query counts on POS and preview!
        for book in extra_books[1:]:
            self.add(1, book=book)
        with self.assertNumQueries(8):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        with self.assertNumQueries(5):
            self.assertEqual(
                self.client.get(reverse("sales:invoice_preview", args=[cart.pk])).status_code,
                200,
            )

        # Measure cart_list with 1 open cart vs 6 open carts -> exact same query count!
        admin_client = Client()
        admin_client.force_login(self.admin)
        with self.assertNumQueries(5):
            self.assertEqual(admin_client.get(reverse("sales:cart_list")).status_code, 200)

        for idx in range(5):
            u = User.objects.create_user(username=f"q_cashier_{idx}", password=PASSWORD)
            u.groups.add(Group.objects.get(name=SALES))
            c = Client()
            c.force_login(u)
            self.add(1, book=extra_books[idx], client=c)
            self.add(2, book=extra_books[idx + 1], client=c)

        with self.assertNumQueries(5):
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
                    data={"book": self.book.pk, "quantity": "3"},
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
