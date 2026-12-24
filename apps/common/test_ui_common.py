"""Regression tests for shared UI components, mobile book cards, sidebar flow, and 404 page."""

import re

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.http import Http404
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.views.defaults import page_not_found

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.catalog_services import DEFAULT_CATALOG_GROUP
from apps.books.models import NhaXuatBan, Sach, TacGia, TheLoai
from apps.common.navigation import build_navigation_menu, resolve_not_found_back_link
from apps.customers.models import KhachHang
from apps.sales.forms import ThanhToanForm
from apps.sales.models import HoaDon

User = get_user_model()


def _create_user_with_roles(username, roles=(), password="Password@123", **extra_fields):
    user = User.objects.create_user(username=username, password=password, **extra_fields)
    for role_name in roles:
        user.groups.add(Group.objects.get(name=role_name))
    return user


def _active_nav_slugs(nav_sections):
    return [
        item["slug"]
        for section in nav_sections
        for item in section["items"]
        if item["is_active"]
    ]


class RadioSelectFormFieldTests(TestCase):
    def test_radio_select_renders_fieldset_legend_required_helptext_and_options(self):
        class PaymentMethodForm(forms.Form):
            phuong_thuc = forms.ChoiceField(
                label="Phương thức thanh toán",
                choices=[("TIEN_MAT", "Tiền mặt"), ("CHUYEN_KHOAN", "Chuyển khoản")],
                widget=forms.RadioSelect,
                help_text="Chọn một hình thức thanh toán.",
            )
            optional_method = forms.ChoiceField(
                label="Tùy chọn phụ",
                required=False,
                choices=[("A", "Lựa chọn A"), ("B", "Lựa chọn B")],
                widget=forms.RadioSelect,
            )

        form = PaymentMethodForm(initial={"phuong_thuc": "TIEN_MAT"})
        html = render_to_string(
            "components/form_field.html",
            {"field": form["phuong_thuc"], "extra_class": "payment-radio"},
        )

        self.assertIn("<fieldset", html)
        self.assertIn("form-group form-group--radio radio-group payment-radio", html)
        self.assertIn('aria-describedby="id_phuong_thuc_helptext"', html)
        self.assertIn('<legend class="form-label">', html)
        self.assertIn("Phương thức thanh toán", html)
        self.assertIn('<span class="form-required" aria-hidden="true"> *</span>', html)
        self.assertNotIn('<label class="form-label"', html)
        self.assertNotIn("form-control-wrap", html)
        self.assertIn('<div class="radio-group__list" id="id_phuong_thuc">', html)
        self.assertIn('<label class="form-check" for="id_phuong_thuc_0">', html)
        self.assertIn('<label class="form-check" for="id_phuong_thuc_1">', html)
        self.assertIn('id="id_phuong_thuc_0"', html)
        self.assertIn('id="id_phuong_thuc_1"', html)
        self.assertIn("checked", html)
        self.assertIn('<span class="form-check__label">Tiền mặt</span>', html)
        self.assertIn('<span class="form-check__label">Chuyển khoản</span>', html)
        self.assertIn(
            '<p class="form-help" id="id_phuong_thuc_helptext">Chọn một hình thức thanh toán.</p>',
            html,
        )

        optional_html = render_to_string(
            "components/form_field.html",
            {"field": form["optional_method"], "hide_label": True},
        )
        self.assertIn('<legend class="form-label sr-only">', optional_html)
        self.assertNotIn("form-required", optional_html)
        self.assertNotIn("aria-describedby", optional_html)

    def test_radio_select_errors_aria_wiring_and_error_summary_link_target(self):
        class RadioValidationForm(forms.Form):
            phuong_thuc = forms.ChoiceField(
                label="Phương thức thanh toán",
                choices=[("TIEN_MAT", "Tiền mặt"), ("CHUYEN_KHOAN", "Chuyển khoản")],
                widget=forms.RadioSelect,
                help_text="Bắt buộc chọn một phương thức.",
                error_messages={"required": "Vui lòng chọn phương thức thanh toán."},
            )
            kenh = forms.ChoiceField(
                label="Kênh bán",
                choices=[("POS", "Tại quầy"), ("ONLINE", "Trực tuyến")],
                widget=forms.RadioSelect,
                error_messages={"required": "Vui lòng chọn kênh bán."},
            )
            ten = forms.CharField(
                label="Tên",
                help_text="Gợi ý tên.",
                error_messages={"required": "Thiếu tên."},
            )

        form = RadioValidationForm(data={})
        self.assertFalse(form.is_valid())
        html = render_to_string(
            "components/form.html",
            {"form": form, "method": "post", "csrf_token": "tok"},
        )

        # RadioSelect with help_text + error matches CharField's aria-describedby wiring.
        self.assertIn('aria-describedby="id_ten_helptext id_ten_error"', html)
        self.assertIn(
            'aria-describedby="id_phuong_thuc_helptext id_phuong_thuc_error"',
            html,
        )
        self.assertIn('id="id_phuong_thuc_helptext"', html)
        self.assertIn('id="id_phuong_thuc_error"', html)

        # RadioSelect with error only wires only the error id.
        self.assertIn('aria-describedby="id_kenh_error"', html)
        self.assertIn('id="id_kenh_error"', html)
        self.assertIn("form-group--error", html)
        self.assertIn('aria-invalid="true"', html)
        self.assertEqual(html.count('role="alert"'), 0)

        # Error summary targets the first focusable radio input for each group.
        self.assertIn('href="#id_phuong_thuc_0"', html)
        self.assertIn('id="id_phuong_thuc_0"', html)
        self.assertIn('href="#id_kenh_0"', html)
        self.assertIn('id="id_kenh_0"', html)

        # auto_id=False emits no dangling ids, aria-describedby, or for="None".
        no_id_form = RadioValidationForm(data={}, auto_id=False)
        self.assertFalse(no_id_form.is_valid())
        no_id_html = render_to_string(
            "components/form_field.html",
            {"field": no_id_form["phuong_thuc"]},
        )
        self.assertNotIn("aria-describedby", no_id_html)
        self.assertNotIn('id="_error"', no_id_html)
        self.assertNotIn('id="_helptext"', no_id_html)
        self.assertNotIn('for="None"', no_id_html)

    def test_sales_payment_form_radio_group_and_other_field_types_unchanged(self):
        payment_form = ThanhToanForm(data={})
        self.assertFalse(payment_form.is_valid())

        radio_html = render_to_string(
            "components/form_field.html",
            {"field": payment_form["phuong_thuc"]},
        )
        self.assertIn("<fieldset", radio_html)
        self.assertIn("<legend", radio_html)
        self.assertIn("Phương thức thanh toán", radio_html)
        self.assertIn('aria-describedby="id_phuong_thuc_error"', radio_html)

        text_html = render_to_string(
            "components/form_field.html",
            {"field": payment_form["so_tien_khach_tra"]},
        )
        self.assertNotIn("<fieldset", text_html)
        self.assertIn('<div class="form-group form-group--error">', text_html)
        self.assertIn('<div class="form-control-wrap">', text_html)

        checkbox_html = render_to_string(
            "components/form_field.html",
            {"field": payment_form["da_xac_nhan_nhan_tien"]},
        )
        self.assertNotIn("<fieldset", checkbox_html)
        self.assertIn("form-group--checkbox", checkbox_html)

        class OtherWidgetsForm(forms.Form):
            select_field = forms.ChoiceField(
                label="Danh mục",
                choices=[("a", "A")],
            )
            textarea_field = forms.CharField(
                label="Ghi chú",
                widget=forms.Textarea,
            )
            multi_checkbox = forms.MultipleChoiceField(
                label="Nhóm",
                choices=[("1", "Một"), ("2", "Hai")],
                widget=forms.CheckboxSelectMultiple,
            )

        other_form = OtherWidgetsForm()
        for field_name in ("select_field", "textarea_field", "multi_checkbox"):
            with self.subTest(field=field_name):
                rendered = render_to_string(
                    "components/form_field.html",
                    {"field": other_form[field_name]},
                )
                self.assertNotIn("<fieldset", rendered)
                self.assertIn('<div class="form-control-wrap">', rendered)

        css = (settings.BASE_DIR / "static" / "css" / "style.css").read_text(
            encoding="utf-8"
        )
        self.assertIn('.form-check input[type="radio"]', css)
        self.assertIn('.form-group--error .form-check input[type="radio"]', css)
        self.assertNotIn('.form-group--error .form-check input[type="checkbox"]', css)
        self.assertIn(".radio-group {", css)
        self.assertIn(".radio-group__list {", css)

    def test_sales_invoice_payment_page_renders_radio_fieldset_and_error_summary(self):
        sales_user = _create_user_with_roles("pay_radio_sales", roles=(SALES,))
        invoice = HoaDon.objects.create(
            ma_hoa_don="HD-2026-990001",
            ma_gio_hang="GH-RADIO-01",
            tong_tien_hang=100000,
            tong_giam_gia=0,
            tong_thanh_toan=100000,
            nguoi_lap=sales_user,
        )
        self.client.force_login(sales_user)
        url = reverse("sales:invoice_payment", kwargs={"ma_hoa_don": invoice.pk})

        get_res = self.client.get(url)
        self.assertEqual(get_res.status_code, 200)
        self.assertContains(get_res, "<fieldset")
        self.assertContains(get_res, '<legend class="form-label">')
        self.assertContains(get_res, "Phương thức thanh toán")
        self.assertContains(get_res, '<div class="radio-group__list" id="id_phuong_thuc">')

        post_res = self.client.post(url, {"so_tien_khach_tra": ""})
        self.assertEqual(post_res.status_code, 200)
        self.assertContains(post_res, 'aria-describedby="id_phuong_thuc_error"')
        self.assertContains(post_res, 'id="id_phuong_thuc_error"')
        self.assertContains(post_res, 'href="#id_phuong_thuc_0"')
        self.assertContains(post_res, 'id="id_phuong_thuc_0"')


class BookListMobileCardTests(TestCase):
    def setUp(self):
        self.admin_user = _create_user_with_roles("book_card_admin", roles=(ADMIN,))
        self.publisher = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-CARD",
            ten_nha_xuat_ban="NXB Trẻ",
        )
        self.author = TacGia.objects.create(
            ma_tac_gia="TG-CARD",
            ten_tac_gia="Nguyễn Nhật Ánh",
        )
        self.category = TheLoai.objects.create(
            ma_the_loai="TL-CARD",
            ten_the_loai="Văn học thiếu nhi",
        )
        self.book = Sach.objects.create(
            ma_sach="BK-CARD-01",
            isbn="9786041009991",
            ten_sach="Cho tôi xin một vé đi tuổi thơ",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=85000,
            nha_xuat_ban=self.publisher,
        )
        self.book.tac_gia.add(self.author)
        self.book.the_loai.add(self.category)

    def test_mobile_css_keeps_book_category_and_year_visible_with_column_labels(self):
        css = (settings.BASE_DIR / "static" / "css" / "style.css").read_text(
            encoding="utf-8"
        )
        mobile_match = re.search(
            r"@media\s*\(max-width:\s*639\.98px\)\s*\{([\s\S]*?)@media\s*\(prefers-reduced-motion",
            css,
        )
        self.assertIsNotNone(mobile_match)
        mobile_css = mobile_match.group(1)

        # Category and year must no longer be clipped/visually hidden on mobile cards.
        hidden_rule = re.search(
            r"\.book-table--cards\s+tbody\s+td\.book-table__category\s*,\s*\.book-table--cards\s+tbody\s+td\.book-table__year\s*\{([^}]*)\}",
            mobile_css,
        )
        self.assertIsNone(hidden_rule)

        # Category cell resets desktop max-width cap on narrow screens while desktop stays unchanged.
        desktop_css = css[: mobile_match.start()]
        self.assertRegex(
            desktop_css,
            r"\.book-table--cards\s+\.book-table__category\s*\{[^}]*max-width:\s*220px;",
        )
        mobile_cat_reset = re.search(
            r"\.book-table--cards\s+tbody\s+td\.book-table__category\s*\{([^}]*)\}",
            mobile_css,
        )
        self.assertIsNotNone(mobile_cat_reset)
        self.assertIn("max-width: none;", mobile_cat_reset.group(1))
        self.assertIn("min-width: 0;", mobile_cat_reset.group(1))

        # Mobile book cards follow the same labeled-row pattern as .list-table--cards.
        mobile_row = re.search(
            r"\.book-table--cards\s+tbody\s+tr\s*\{([^}]*)\}",
            mobile_css,
        )
        self.assertIsNotNone(mobile_row)
        self.assertIn("display: flex;", mobile_row.group(1))
        self.assertIn("flex-direction: column;", mobile_row.group(1))

        labeled_cells = re.search(
            r"\.book-table--cards\s+tbody\s+td\.book-table__category,\s*"
            r"\.book-table--cards\s+tbody\s+td\.book-table__year,\s*"
            r"\.book-table--cards\s+tbody\s+td\.book-table__price,\s*"
            r"\.book-table--cards\s+tbody\s+td\.book-table__stock\s*\{([^}]*)\}",
            mobile_css,
        )
        self.assertIsNotNone(labeled_cells)
        self.assertIn("display: grid;", labeled_cells.group(1))
        self.assertIn("grid-template-columns: auto minmax(0, 1fr);", labeled_cells.group(1))
        self.assertNotIn("clip:", labeled_cells.group(1))

        for selector, expected_label in (
            (r"\.book-table--cards\s+tbody\s+td\.book-table__category::before", '"Thể loại:"'),
            (r"\.book-table--cards\s+tbody\s+td\.book-table__year::before", '"Năm XB:"'),
            (r"\.book-table--cards\s+tbody\s+td\.book-table__price::before", '"Giá bán:"'),
            (r"\.book-table--cards\s+tbody\s+td\.book-table__stock::before", '"Tồn:"'),
        ):
            with self.subTest(label=expected_label):
                match = re.search(
                    r"(?:^|\n)\s*" + selector + r"\s*\{\s*content:\s*" + re.escape(expected_label) + r";",
                    mobile_css,
                )
                self.assertIsNotNone(match)

        stock_badge_rule = re.search(
            r"\.book-table--cards\s+tbody\s+td\.book-table__stock\s*>\s*\.badge\s*\{([^}]*)\}",
            mobile_css,
        )
        self.assertIsNotNone(stock_badge_rule)
        self.assertIn("justify-self: end;", stock_badge_rule.group(1))

    def test_book_search_and_manage_list_render_expected_card_columns(self):
        self.client.force_login(self.admin_user)

        search_res = self.client.get(reverse("books:search"))
        self.assertEqual(search_res.status_code, 200)
        self.assertContains(search_res, "book-table--cards")
        self.assertContains(
            search_res,
            '<td role="cell" class="book-table__category">Văn học thiếu nhi</td>',
            html=True,
        )
        self.assertContains(
            search_res,
            '<td role="cell" class="book-table__num book-table__year">2024</td>',
            html=True,
        )

        manage_res = self.client.get(reverse("books:manage_list"))
        self.assertEqual(manage_res.status_code, 200)
        self.assertContains(manage_res, "book-table--cards")
        self.assertContains(
            manage_res,
            '<td role="cell" class="book-table__category">Văn học thiếu nhi</td>',
            html=True,
        )
        self.assertNotContains(manage_res, "book-table__year")


class SidebarActiveItemFlowTests(TestCase):
    def setUp(self):
        self.admin_user = _create_user_with_roles("nav_admin", roles=(ADMIN,))
        self.inv_user = _create_user_with_roles("nav_inv", roles=(INVENTORY,))
        self.sales_user = _create_user_with_roles("nav_sales", roles=(SALES,))
        self.admin_sales_user = _create_user_with_roles(
            "nav_admin_sales", roles=(ADMIN, SALES)
        )
        self.publisher = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB-NAV",
            ten_nha_xuat_ban="NXB Kim Đồng",
        )
        self.book = Sach.objects.create(
            ma_sach="BK-NAV-01",
            isbn="9786041008888",
            ten_sach="Dế Mèn phiêu lưu ký",
            nam_xuat_ban=2023,
            gia_ban_hien_hanh=68000,
            nha_xuat_ban=self.publisher,
        )

    def _assert_single_active(self, response, expected_slug):
        self.assertEqual(
            _active_nav_slugs(response.context["nav_sections"]),
            [expected_slug],
        )
        html = response.content.decode("utf-8")
        sidebar_match = re.search(r'<aside id="sidebar"[\s\S]*?</aside>', html)
        self.assertIsNotNone(sidebar_match)
        sidebar_html = sidebar_match.group(0)
        self.assertEqual(sidebar_html.count('aria-current="page"'), 1)
        self.assertEqual(sidebar_html.count("sidebar-link--active"), 1)

    def test_book_detail_and_management_screens_highlight_correct_sidebar_item(self):
        detail_url = reverse("books:detail", kwargs={"ma_sach": self.book.ma_sach})

        # Admin and Inventory: ?source=manage highlights "Quản lý sách", otherwise "Tra cứu sách".
        for user in (self.admin_user, self.inv_user):
            self.client.force_login(user)

            with self.subTest(user=user.username, case="detail_from_manage"):
                res = self.client.get(f"{detail_url}?source=manage&q=De&page=2")
                self.assertEqual(res.status_code, 200)
                self._assert_single_active(res, "books")

            with self.subTest(user=user.username, case="detail_from_search"):
                res = self.client.get(detail_url)
                self.assertEqual(res.status_code, 200)
                self._assert_single_active(res, "book-search")

            with self.subTest(user=user.username, case="detail_other_source"):
                res = self.client.get(f"{detail_url}?source=search")
                self.assertEqual(res.status_code, 200)
                self._assert_single_active(res, "book-search")

            with self.subTest(user=user.username, case="search_list_ignores_source"):
                res = self.client.get(f"{reverse('books:search')}?source=manage")
                self.assertEqual(res.status_code, 200)
                self._assert_single_active(res, "book-search")

            with self.subTest(user=user.username, case="catalog_ignores_source"):
                catalog_url = reverse(
                    "books:catalog_list",
                    kwargs={"group": DEFAULT_CATALOG_GROUP},
                )
                res = self.client.get(f"{catalog_url}?source=manage")
                self.assertEqual(res.status_code, 200)
                self._assert_single_active(res, "catalog")

            for route_name, kwargs in (
                ("books:manage_list", {}),
                ("books:create", {}),
                ("books:update", {"ma_sach": self.book.ma_sach}),
                ("books:discontinue", {"ma_sach": self.book.ma_sach}),
            ):
                with self.subTest(user=user.username, route=route_name):
                    res = self.client.get(reverse(route_name, kwargs=kwargs))
                    self.assertEqual(res.status_code, 200)
                    self._assert_single_active(res, "books")

        # Admin also reaches book delete confirmation from management detail.
        self.client.force_login(self.admin_user)
        delete_res = self.client.get(
            reverse("books:delete", kwargs={"ma_sach": self.book.ma_sach})
        )
        self.assertEqual(delete_res.status_code, 200)
        self._assert_single_active(delete_res, "books")

        # Sales user does NOT have "Quản lý sách" in menu: ?source=manage is ignored.
        self.client.force_login(self.sales_user)
        sales_res = self.client.get(f"{detail_url}?source=manage")
        self.assertEqual(sales_res.status_code, 200)
        self._assert_single_active(sales_res, "book-search")

    def test_attendance_adjust_highlights_manage_attendance_never_personal(self):
        adjust_url = reverse("staff:attendance_adjust")

        for user in (self.admin_user, self.admin_sales_user):
            self.client.force_login(user)
            for url in (adjust_url, f"{adjust_url}?employee=1&work_date=2026-12-21"):
                with self.subTest(user=user.username, url=url):
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, 200)
                    self._assert_single_active(res, "attendance")

        # Multi-role user still gets correct highlights on personal & manage attendance.
        self.client.force_login(self.admin_sales_user)
        me_res = self.client.get(reverse("staff:attendance_me"))
        self.assertEqual(me_res.status_code, 200)
        self._assert_single_active(me_res, "my-attendance")

        manage_res = self.client.get(reverse("staff:attendance_manage"))
        self.assertEqual(manage_res.status_code, 200)
        self._assert_single_active(manage_res, "attendance")

        # Unit checks across subpaths and non-admin roles: never "my-attendance", at most 1 active.
        for path in ("/attendance/adjust/", "/attendance/adjust/123/", "/attendance/adjust"):
            for roles, expected in (
                ({ADMIN}, ["attendance"]),
                ({ADMIN, SALES}, ["attendance"]),
                ({ADMIN, INVENTORY}, ["attendance"]),
                ({SALES}, []),
                ({INVENTORY}, []),
                ({SALES, INVENTORY}, []),
                (set(), []),
            ):
                with self.subTest(path=path, roles=sorted(roles)):
                    sections = build_navigation_menu(roles, path)
                    active = _active_nav_slugs(sections)
                    self.assertEqual(active, expected)
                    self.assertLessEqual(len(active), 1)
                    self.assertNotIn("my-attendance", active)

    def test_customer_pages_opened_from_loyalty_highlight_loyalty_sidebar_item(self):
        customer = KhachHang.objects.create(
            ho_ten="Khách Sidebar", so_dien_thoai="0909887766"
        )
        subpaths = [
            reverse("customers:detail", kwargs={"ma_khach_hang": customer.pk}),
            reverse("customers:points", kwargs={"ma_khach_hang": customer.pk}),
            reverse("customers:update", kwargs={"ma_khach_hang": customer.pk}),
        ]
        admin_only_subpaths = [
            reverse("customers:deactivate", kwargs={"ma_khach_hang": customer.pk}),
            reverse("customers:delete", kwargs={"ma_khach_hang": customer.pk}),
        ]

        for user in (self.admin_user, self.sales_user):
            self.client.force_login(user)
            paths = subpaths + (admin_only_subpaths if user == self.admin_user else [])
            for path in paths:
                with self.subTest(user=user.username, path=path, source="loyalty"):
                    res = self.client.get(f"{path}?source=loyalty&q=Khach&list_page=2")
                    self.assertEqual(res.status_code, 200)
                    self._assert_single_active(res, "loyalty")
                with self.subTest(user=user.username, path=path, source="none"):
                    res = self.client.get(path)
                    self.assertEqual(res.status_code, 200)
                    self._assert_single_active(res, "customers")

            # Customer list and create ignore ?source=loyalty.
            for fixed_path in (reverse("customers:list"), reverse("customers:create")):
                with self.subTest(user=user.username, fixed_path=fixed_path):
                    res = self.client.get(f"{fixed_path}?source=loyalty")
                    self.assertEqual(res.status_code, 200)
                    self._assert_single_active(res, "customers")

        # Roles without "loyalty" never get "loyalty" highlighted even with ?source=loyalty.
        sections = build_navigation_menu(
            {INVENTORY},
            reverse("customers:detail", kwargs={"ma_khach_hang": customer.pk}),
            query_params={"source": "loyalty"},
        )
        self.assertEqual(_active_nav_slugs(sections), [])


@override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
class Contextual404PageTests(TestCase):
    def setUp(self):
        self.admin_user = _create_user_with_roles("nf_admin", roles=(ADMIN,))
        self.sales_user = _create_user_with_roles("nf_sales", roles=(SALES,))
        self.inv_user = _create_user_with_roles("nf_inv", roles=(INVENTORY,))
        self.no_role_user = _create_user_with_roles("nf_norole")
        self.superuser = User.objects.create_superuser(
            username="nf_super",
            email="nfsuper@example.com",
            password="Password@123",
        )

    def test_404_shows_module_list_button_for_allowed_users(self):
        cases = [
            (
                self.admin_user,
                "/customers/KH9999/",
                reverse("customers:list"),
                "Quay lại danh sách khách hàng",
            ),
            (
                self.sales_user,
                "/customers/KH9999/edit/",
                reverse("customers:list"),
                "Quay lại danh sách khách hàng",
            ),
            (
                self.sales_user,
                "/customers/KH9999/points/",
                reverse("customers:list"),
                "Quay lại danh sách khách hàng",
            ),
            (
                self.sales_user,
                "/customers/KH9999/?source=loyalty",
                reverse("customers:loyalty"),
                "Quay lại khách hàng thân thiết",
            ),
            (
                self.admin_user,
                "/sales/invoices/HD9999/",
                reverse("sales:invoice_list"),
                "Quay lại danh sách hóa đơn",
            ),
            (
                self.sales_user,
                "/sales/invoices/HD9999/payment/",
                reverse("sales:invoice_list"),
                "Quay lại danh sách hóa đơn",
            ),
            (
                self.sales_user,
                "/sales/pos/99999/invoice-preview/",
                reverse("sales:pos"),
                "Quay lại bán hàng tại quầy",
            ),
            (
                self.sales_user,
                "/sales/pos/khong-ton-tai/",
                reverse("sales:pos"),
                "Quay lại bán hàng tại quầy",
            ),
            (
                self.admin_user,
                "/sales/pos/99999/",
                reverse("sales:pos"),
                "Quay lại bán hàng tại quầy",
            ),
            (
                self.admin_user,
                "/modules/store-settings/khong-ton-tai/",
                reverse("store_settings"),
                "Quay lại cấu hình cửa hàng",
            ),
            (
                self.admin_user,
                "/employees/99999/",
                reverse("staff:employee_list"),
                "Quay lại danh sách nhân viên",
            ),
            (
                self.superuser,
                "/employees/99999/edit/",
                reverse("staff:employee_list"),
                "Quay lại danh sách nhân viên",
            ),
            (
                self.admin_user,
                "/accounts/99999/edit/",
                reverse("accounts:user_list"),
                "Quay lại danh sách tài khoản",
            ),
            (
                self.admin_user,
                "/accounts/99999/",
                reverse("accounts:user_list"),
                "Quay lại danh sách tài khoản",
            ),
        ]

        dashboard_url = reverse("dashboard")
        for user, missing_url, expected_href, expected_label in cases:
            with self.subTest(user=user.username, url=missing_url):
                self.client.force_login(user)
                res = self.client.get(missing_url)
                self.assertEqual(res.status_code, 404)
                self.assertTemplateUsed(res, "404.html")
                self.assertContains(res, f'href="{expected_href}"', status_code=404)
                self.assertContains(res, expected_label, status_code=404)
                self.assertContains(res, f'href="{dashboard_url}"', status_code=404)
                self.assertContains(res, "Quay lại bảng điều khiển", status_code=404)
                self.assertNotContains(res, reverse("login"), status_code=404)

    def test_404_never_shows_link_to_inaccessible_module(self):
        disallowed_cases = [
            (self.inv_user, "/customers/khong-ton-tai/sub/", reverse("customers:list")),
            (self.inv_user, "/sales/invoices/khong-ton-tai/sub/", reverse("sales:invoice_list")),
            (self.inv_user, "/sales/pos/khong-ton-tai/", reverse("sales:pos")),
            (self.inv_user, "/modules/store-settings/khong-ton-tai/", reverse("store_settings")),
            (self.sales_user, "/modules/store-settings/khong-ton-tai/", reverse("store_settings")),
            (self.inv_user, "/employees/khong-ton-tai/", reverse("staff:employee_list")),
            (self.inv_user, "/accounts/khong-ton-tai/", reverse("accounts:user_list")),
            (self.sales_user, "/employees/khong-ton-tai/", reverse("staff:employee_list")),
            (self.sales_user, "/accounts/khong-ton-tai/", reverse("accounts:user_list")),
            (self.no_role_user, "/customers/khong-ton-tai/sub/", reverse("customers:list")),
            (self.no_role_user, "/sales/invoices/khong-ton-tai/sub/", reverse("sales:invoice_list")),
            (self.no_role_user, "/employees/khong-ton-tai/", reverse("staff:employee_list")),
            (self.no_role_user, "/accounts/khong-ton-tai/", reverse("accounts:user_list")),
        ]

        dashboard_url = reverse("dashboard")
        for user, missing_url, forbidden_href in disallowed_cases:
            with self.subTest(user=user.username, url=missing_url):
                self.client.force_login(user)
                res = self.client.get(missing_url)
                self.assertEqual(res.status_code, 404)
                self.assertTemplateUsed(res, "404.html")
                self.assertNotContains(res, f'href="{forbidden_href}"', status_code=404)
                self.assertContains(res, f'href="{dashboard_url}"', status_code=404)

    def test_404_anonymous_user_sees_same_page_as_today_without_module_links(self):
        dashboard_url = reverse("dashboard")
        login_url = reverse("login")
        module_urls = [
            reverse("customers:list"),
            reverse("sales:invoice_list"),
            reverse("staff:employee_list"),
            reverse("accounts:user_list"),
        ]
        for missing_url in (
            "/customers/khong-ton-tai/sub/",
            "/sales/invoices/khong-ton-tai/sub/",
            "/employees/khong-ton-tai/",
            "/accounts/khong-ton-tai/",
            "/duong-dan-khong-ton-tai/",
        ):
            with self.subTest(url=missing_url):
                res = self.client.get(missing_url)
                self.assertEqual(res.status_code, 404)
                self.assertTemplateUsed(res, "404.html")
                self.assertContains(res, f'href="{dashboard_url}"', status_code=404)
                self.assertContains(res, f'href="{login_url}"', status_code=404)
                for module_href in module_urls:
                    self.assertNotContains(res, f'href="{module_href}"', status_code=404)

    def test_404_dashboard_and_placeholder_subpaths_skip_back_module(self):
        dashboard_url = reverse("dashboard")
        self.client.force_login(self.admin_user)
        dash_404 = self.client.get("/dashboard/khong-ton-tai/")
        self.assertEqual(dash_404.status_code, 404)
        self.assertContains(dash_404, f'href="{dashboard_url}"', count=1, status_code=404)

        self.client.force_login(self.admin_user)
        reports_url = reverse("module_placeholder", kwargs={"slug": "reports"})
        reports_404 = self.client.get("/modules/reports/khong-ton-tai/")
        self.assertEqual(reports_404.status_code, 404)
        self.assertNotContains(reports_404, f'href="{reports_url}"', status_code=404)
        self.assertContains(reports_404, f'href="{dashboard_url}"', count=1, status_code=404)

    def test_404_never_raises_on_edge_requests_and_malformed_inputs(self):
        # Raw RequestFactory request without AuthenticationMiddleware / user attribute.
        raw_request = RequestFactory().get("/customers/KH9999/")
        response = page_not_found(raw_request, Http404("Not found"))
        self.assertEqual(response.status_code, 404)
        self.assertIn("Không tìm thấy trang", response.content.decode("utf-8"))

        # Empty or partial template contexts never raise.
        for ctx in ({}, {"not_found_back_link": None}, {"not_found_back_link": {}}):
            html = render_to_string("404.html", ctx)
            self.assertIn("Không tìm thấy trang", html)
            self.assertIn(reverse("dashboard"), html)

        # Helper handles empty/non-string paths safely.
        self.assertIsNone(resolve_not_found_back_link([], "/customers/KH9999/"))
        self.assertIsNone(resolve_not_found_back_link([{"items": []}], ""))
        self.assertIsNone(resolve_not_found_back_link([{"items": []}], None))

        # Unicode / special-char missing URLs under module paths never raise.
        self.client.force_login(self.admin_user)
        for path in (
            "/customers/kh%C3%A1ch-h%C3%A0ng-404/sub/",
            "/sales/invoices/HD%3Cscript%3E/sub/",
            "/employees/%E2%9C%93/",
            "/accounts/%E2%9C%93/",
        ):
            with self.subTest(path=path):
                res = self.client.get(path)
                self.assertEqual(res.status_code, 404)
                self.assertTemplateUsed(res, "404.html")

    @override_settings(DATA_UPLOAD_MAX_NUMBER_FIELDS=5)
    def test_404_never_raises_when_query_exceeds_max_number_fields(self):
        oversized_query = "&".join(f"f{i}={i}" for i in range(10))
        self.client.force_login(self.admin_user)

        for missing_path, expected_href in (
            ("/customers/KH9999/", reverse("customers:list")),
            ("/sales/invoices/HD9999/", reverse("sales:invoice_list")),
            ("/employees/99999/", reverse("staff:employee_list")),
            ("/accounts/99999/edit/", reverse("accounts:user_list")),
            ("/duong-dan-khong-ton-tai/", reverse("dashboard")),
        ):
            with self.subTest(path=missing_path):
                res = self.client.get(f"{missing_path}?{oversized_query}")
                self.assertEqual(res.status_code, 404)
                self.assertTemplateUsed(res, "404.html")
                self.assertContains(res, f'href="{expected_href}"', status_code=404)
                self.assertContains(
                    res, f'href="{reverse("dashboard")}"', status_code=404
                )

        # Even on a book-detail path (which inspects ?source=manage), an oversized
        # query string in page_not_found is caught and still returns 404.
        book_404_request = RequestFactory().get(f"/books/BK-404/?{oversized_query}")
        book_404_request.user = self.admin_user
        response = page_not_found(book_404_request, Http404("Not found"))
        self.assertEqual(response.status_code, 404)
        html = response.content.decode("utf-8")
        self.assertIn("Không tìm thấy trang", html)
        self.assertIn(f'href="{reverse("books:search")}"', html)
        self.assertIn(f'href="{reverse("dashboard")}"', html)
