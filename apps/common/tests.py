"""Tests for shared frontend layout, auth routes, role-based navigation, and UI kit."""

import re
import unicodedata

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.common.navigation import (
    MENU_SECTIONS,
    PLACEHOLDER_ITEMS_BY_SLUG,
    get_placeholder_item,
)
from apps.common.views import NO_ROLE_WARNING

User = get_user_model()


def _create_user_with_roles(username, roles=(), password="Password@123", **extra_fields):
    user = User.objects.create_user(username=username, password=password, **extra_fields)
    for role_name in roles:
        user.groups.add(Group.objects.get(name=role_name))
    return user


def _extract_nav_slugs(response):
    return [
        item["slug"]
        for section in response.context["nav_sections"]
        for item in section["items"]
    ]


def _extract_nav_section_titles(response):
    return [section["title"] for section in response.context["nav_sections"]]


class PublicAndRedirectTests(TestCase):
    def test_health_endpoint_returns_ok(self):
        response = self.client.get(reverse("health_check"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_home_redirects_to_dashboard(self):
        response = self.client.get(reverse("home"))
        self.assertRedirects(
            response,
            reverse("dashboard"),
            fetch_redirect_response=False,
        )

    def test_anonymous_redirected_to_login_for_protected_urls(self):
        protected_urls = [
            reverse("dashboard"),
            reverse("module_placeholder", kwargs={"slug": "reports"}),
            reverse("sales:pos"),
            reverse("store_settings"),
            reverse("module_placeholder", kwargs={"slug": "nonexistent"}),
            reverse("ui_kit"),
        ]
        login_url = reverse("login")
        for url in protected_urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertRedirects(
                    response,
                    f"{login_url}?next={url}",
                    fetch_redirect_response=False,
                )


class AuthenticationTests(TestCase):
    def setUp(self):
        self.user = _create_user_with_roles(
            "sales_user",
            roles=(SALES,),
            password="Password@123",
            first_name="Minh",
            last_name="Anh",
        )

    def test_login_page_is_standalone_vietnamese(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/login.html")
        self.assertNotContains(response, 'id="sidebar"')
        self.assertContains(response, "Tên đăng nhập")
        self.assertContains(response, "Mật khẩu")
        self.assertContains(response, "Đăng nhập")
        self.assertEqual(response.context["nav_sections"], [])

    def test_login_success_redirects_to_dashboard(self):
        response = self.client.post(
            reverse("login"),
            {"username": "sales_user", "password": "Password@123"},
        )
        self.assertRedirects(response, reverse("dashboard"))

    def test_login_supports_next_redirect(self):
        target = reverse("ui_kit")
        response = self.client.post(
            f"{reverse('login')}?next={target}",
            {"username": "sales_user", "password": "Password@123", "next": target},
        )
        self.assertRedirects(response, target)

    def test_login_wrong_password_shows_error(self):
        response = self.client.post(
            reverse("login"),
            {"username": "sales_user", "password": "WrongPassword!"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tên đăng nhập hoặc mật khẩu không đúng")
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_authenticated_user_on_login_redirects_to_dashboard(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("login"))
        self.assertRedirects(response, reverse("dashboard"))

    def test_logout_via_post_redirects_to_login(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        followup = self.client.get(reverse("dashboard"))
        self.assertEqual(followup.status_code, 302)

    def test_logout_via_get_is_not_allowed(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("logout"))
        self.assertEqual(response.status_code, 405)

    def test_login_normalizes_nfd_unicode_username(self):
        nfc_username = unicodedata.normalize("NFC", "Thảo")
        nfd_username = unicodedata.normalize("NFD", "Thảo")
        self.assertNotEqual(nfc_username, nfd_username)

        user = _create_user_with_roles(
            nfc_username, roles=(SALES,), password="Password@123"
        )
        response = self.client.post(
            reverse("login"),
            {"username": nfd_username, "password": "Password@123"},
        )
        self.assertRedirects(response, reverse("dashboard"))
        self.assertEqual(response.wsgi_request.user.pk, user.pk)


class RoleBasedNavigationTests(TestCase):
    EXPECTED_ADMIN_SLUGS = [
        "dashboard",
        "pos",
        "invoices",
        "returns",
        "customers",
        "loyalty",
        "book-search",
        "books",
        "catalog",
        "suppliers",
        "imports",
        "stock",
        "attendance",
        "employees",
        "user-accounts",
        "roles",
        "reports",
        "store-settings",
    ]
    EXPECTED_SALES_SLUGS = [
        "dashboard",
        "pos",
        "invoices",
        "customers",
        "loyalty",
        "book-search",
        "stock",
        "my-attendance",
    ]
    EXPECTED_INVENTORY_SLUGS = [
        "dashboard",
        "book-search",
        "books",
        "catalog",
        "suppliers",
        "imports",
        "stock",
        "my-attendance",
    ]

    def test_admin_role_menu(self):
        user = _create_user_with_roles("u_admin", roles=(ADMIN,))
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(_extract_nav_slugs(response), self.EXPECTED_ADMIN_SLUGS)
        self.assertEqual(
            _extract_nav_section_titles(response),
            ["Tổng quan", "Bán hàng", "Khách hàng", "Sách và kho", "Nhân sự", "Quản trị"],
        )
        self.assertContains(response, "Bán hàng tại quầy")
        self.assertNotContains(response, "Chấm công cá nhân")

    def test_sales_role_menu(self):
        user = _create_user_with_roles("u_sales", roles=(SALES,))
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(_extract_nav_slugs(response), self.EXPECTED_SALES_SLUGS)
        self.assertEqual(
            _extract_nav_section_titles(response),
            ["Tổng quan", "Bán hàng", "Khách hàng", "Sách và kho", "Nhân sự"],
        )
        self.assertNotIn("Quản trị", _extract_nav_section_titles(response))
        self.assertNotContains(response, "Hủy và hoàn trả")
        self.assertNotContains(response, "Quản lý sách")

    def test_inventory_role_menu(self):
        user = _create_user_with_roles("u_inv", roles=(INVENTORY,))
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(_extract_nav_slugs(response), self.EXPECTED_INVENTORY_SLUGS)
        self.assertEqual(
            _extract_nav_section_titles(response),
            ["Tổng quan", "Sách và kho", "Nhân sự"],
        )
        self.assertNotContains(response, "Hóa đơn")
        self.assertNotContains(response, "Khách hàng thân thiết")

    def test_multi_role_user_gets_union_of_menus(self):
        user = _create_user_with_roles("u_multi", roles=(SALES, INVENTORY))
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))

        expected_union = set(self.EXPECTED_SALES_SLUGS) | set(self.EXPECTED_INVENTORY_SLUGS)
        self.assertEqual(set(_extract_nav_slugs(response)), expected_union)
        self.assertEqual(
            _extract_nav_section_titles(response),
            ["Tổng quan", "Bán hàng", "Khách hàng", "Sách và kho", "Nhân sự"],
        )
        self.assertContains(response, "Nhân viên bán hàng")
        self.assertContains(response, "Nhân viên kho")

    def test_superuser_without_group_gets_admin_menu(self):
        superuser = User.objects.create_superuser(
            username="super_no_group",
            email="super@example.com",
            password="Password@123",
        )
        self.client.force_login(superuser)
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(_extract_nav_slugs(response), self.EXPECTED_ADMIN_SLUGS)
        self.assertContains(response, "Quản trị viên")
        self.assertNotContains(response, NO_ROLE_WARNING)

    def test_user_without_role_sees_only_dashboard_and_warning(self):
        user = _create_user_with_roles("u_norole")
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(_extract_nav_slugs(response), ["dashboard"])
        self.assertEqual(_extract_nav_section_titles(response), ["Tổng quan"])
        self.assertEqual(response.context["module_sections"], [])
        self.assertContains(response, NO_ROLE_WARNING)
        self.assertContains(response, "Chưa gán vai trò")

    def test_active_navigation_item_highlighted(self):
        user = _create_user_with_roles("u_inv_active", roles=(INVENTORY,))
        self.client.force_login(user)

        dash_res = self.client.get(reverse("dashboard"))
        self.assertContains(dash_res, 'aria-current="page"', count=1)
        self.assertContains(dash_res, "sidebar-link--active", count=1)

        books_res = self.client.get(reverse("books:manage_list"))
        self.assertContains(books_res, 'aria-current="page"', count=1)
        active_items = [
            item["slug"]
            for section in books_res.context["nav_sections"]
            for item in section["items"]
            if item["is_active"]
        ]
        self.assertEqual(active_items, ["books"])

    def test_context_processor_skips_queries_for_anonymous_user(self):
        with self.assertNumQueries(0):
            response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["nav_sections"], [])

    def test_dashboard_greeting_prefers_full_name_then_username(self):
        named = _create_user_with_roles(
            "named_user", roles=(SALES,), first_name="Nguyễn", last_name="An"
        )
        self.client.force_login(named)
        res_named = self.client.get(reverse("dashboard"))
        self.assertContains(res_named, "Xin chào, Nguyễn An")
        self.assertContains(res_named, f'action="{reverse("logout")}"')

        unnamed = _create_user_with_roles("plain_user", roles=(SALES,))
        self.client.force_login(unnamed)
        res_unnamed = self.client.get(reverse("dashboard"))
        self.assertContains(res_unnamed, "Xin chào, plain_user")

    def test_sidebar_toggle_and_drawer_accessibility_markup(self):
        user = _create_user_with_roles("a11y_user", roles=(SALES,))
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))
        html = response.content.decode("utf-8")

        toggle_match = re.search(r"<button\b[^>]*data-sidebar-toggle[^>]*>", html)
        self.assertIsNotNone(toggle_match)
        toggle_tag = toggle_match.group(0)
        self.assertIn('aria-controls="sidebar"', toggle_tag)
        self.assertIn('aria-expanded="false"', toggle_tag)

        aside_match = re.search(r'<aside\b[^>]*id="sidebar"[^>]*>', html)
        self.assertIsNotNone(aside_match)
        aside_tag = aside_match.group(0)
        self.assertNotIn("inert", aside_tag)
        self.assertNotIn('aria-hidden="true"', aside_tag)
        self.assertIn('tabindex="-1"', aside_tag)

        self.assertIn("data-sidebar-close", html)
        self.assertIn("data-sidebar-overlay hidden", html)

    def test_header_long_username_has_title_attribute_and_truncation_css(self):
        long_username = "nhan.vien.ban.hang.rat.dai@bookstore.example.com"
        user = _create_user_with_roles(long_username, roles=(SALES,))
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(
            response,
            f'<span class="user-summary__name" title="{long_username}">{long_username}</span>',
            html=True,
        )

        css = (settings.BASE_DIR / "static" / "css" / "style.css").read_text(encoding="utf-8")
        name_rule = re.search(r"\.user-summary__name\s*\{([^}]*)\}", css)
        self.assertIsNotNone(name_rule)
        self.assertIn("text-overflow: ellipsis", name_rule.group(1))
        self.assertIn("overflow: hidden", name_rule.group(1))

        right_rule = re.search(r"\.app-header__right\s*\{([^}]*)\}", css)
        self.assertIsNotNone(right_rule)
        self.assertIn("min-width: 0", right_rule.group(1))
        self.assertNotIn("flex-shrink: 0", right_rule.group(1))

    def test_css_transition_declarations_do_not_use_shorthand_var_as_delay(self):
        css = (settings.BASE_DIR / "static" / "css" / "style.css").read_text(encoding="utf-8")

        dur_match = re.search(r"--transition-base-duration\s*:\s*([^;]+);", css)
        self.assertIsNotNone(dur_match)
        self.assertRegex(dur_match.group(1).strip(), r"^\d+(?:\.\d+)?m?s$")
        self.assertIn("visibility 0s linear var(--transition-base-duration)", css)

        time_token_re = re.compile(r"\b\d+(?:\.\d+)?m?s\b")
        shorthand_delay_re = re.compile(r"var\(--transition-(?:base|fast)\)")
        for match in re.finditer(r"transition\s*:\s*([^;]+);", css):
            for layer in match.group(1).split(","):
                time_match = time_token_re.search(layer)
                if time_match:
                    remainder = layer[time_match.end():]
                    self.assertIsNone(
                        shorthand_delay_re.search(remainder),
                        f"Invalid shorthand transition var used as delay: {layer.strip()}",
                    )

    def test_dashboard_queries_group_membership_only_once(self):
        user = _create_user_with_roles("perf_user", roles=(SALES,))
        self.client.force_login(user)

        # Expected 3 queries on authenticated GET /dashboard/:
        # 1. django_session lookup (SessionMiddleware)
        # 2. auth_user lookup (AuthenticationMiddleware)
        # 3. auth_group lookup (get_request_user_roles, reused by view & context processor)
        with self.assertNumQueries(3 + 3) as ctx:  # session UPDATE and two savepoint queries
            response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        group_queries = [q for q in ctx.captured_queries if "auth_group" in q["sql"]]
        self.assertEqual(len(group_queries), 1)

    def test_module_placeholder_queries_group_membership_only_once(self):
        user = _create_user_with_roles("perf_admin", roles=(ADMIN,))
        self.client.force_login(user)

        # Same 3 queries: session, user, and one cached group-membership query.
        with self.assertNumQueries(3 + 3) as ctx:  # session UPDATE and two savepoint queries
            response = self.client.get(
                reverse("module_placeholder", kwargs={"slug": "reports"})
            )

        self.assertRedirects(response, reverse("reports:dashboard"), fetch_redirect_response=False)
        group_queries = [q for q in ctx.captured_queries if "auth_group" in q["sql"]]
        self.assertEqual(len(group_queries), 1)


class ModulePlaceholderTests(TestCase):
    def setUp(self):
        self.admin_user = _create_user_with_roles("p_admin", roles=(ADMIN,))
        self.sales_user = _create_user_with_roles("p_sales", roles=(SALES,))
        self.inv_user = _create_user_with_roles("p_inv", roles=(INVENTORY,))
        self.no_role_user = _create_user_with_roles("p_none")

    def test_allowed_placeholder_returns_200_with_label_and_srs(self):
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse("module_placeholder", kwargs={"slug": "reports"}))
        self.assertRedirects(response, reverse("reports:dashboard"))
        self.assertRedirects(self.client.get(reverse("module_placeholder", kwargs={"slug": "returns"})), reverse("sales:return_list"))

    def test_disallowed_placeholder_returns_403(self):
        cases = [
            (self.sales_user, "returns"),
            (self.sales_user, "reports"),
            (self.inv_user, "returns"),
            (self.inv_user, "reports"),
            (self.no_role_user, "reports"),
            (self.no_role_user, "returns"),
        ]
        for user, slug in cases:
            with self.subTest(user=user.username, slug=slug):
                self.client.force_login(user)
                response = self.client.get(
                    reverse("module_placeholder", kwargs={"slug": slug})
                )
                self.assertEqual(response.status_code, 403)
                self.assertTemplateUsed(response, "403.html")

    def test_superuser_without_group_placeholder_access(self):
        superuser = User.objects.create_superuser(
            username="p_super", email="psuper@example.com", password="Password@123"
        )
        self.client.force_login(superuser)
        allowed = self.client.get(
            reverse("module_placeholder", kwargs={"slug": "reports"})
        )
        self.assertRedirects(allowed, reverse("reports:dashboard"))

        disallowed = self.client.get(reverse("sales:invoice_preview", kwargs={"cart_id": 1}))
        self.assertEqual(disallowed.status_code, 403)
        self.assertRedirects(
            self.client.get(reverse("sales:pos")),
            reverse("sales:cart_list"),
        )

    def test_unknown_and_dashboard_slug_return_404(self):
        self.client.force_login(self.admin_user)
        for slug in ("khong-ton-tai", "dashboard", "books", "pos"):
            with self.subTest(slug=slug):
                response = self.client.get(
                    reverse("module_placeholder", kwargs={"slug": slug})
                )
                self.assertEqual(response.status_code, 404)

    def test_wired_menu_items_reverse_and_return_404_as_placeholders(self):
        wired_items = [
            item
            for section in MENU_SECTIONS
            for item in section.items
            if item.url_name is not None
        ]
        self.assertTrue(
            {"pos", "store-settings", "my-attendance", "attendance", "employees", "user-accounts", "roles"}.issubset(
                {item.slug for item in wired_items}
            )
        )
        self.client.force_login(self.admin_user)
        for item in wired_items:
            with self.subTest(slug=item.slug, url_name=item.url_name):
                if item.slug in {"reports", "returns"}:
                    self.assertRedirects(self.client.get(reverse("module_placeholder", kwargs={"slug": item.slug})), item.get_url())
                    continue
                self.assertNotIn(item.slug, PLACEHOLDER_ITEMS_BY_SLUG)
                self.assertIsNone(get_placeholder_item(item.slug))
                self.assertTrue(item.get_url().startswith("/"))
                placeholder_url = reverse("module_placeholder", kwargs={"slug": item.slug})
                response = self.client.get(placeholder_url)
                if placeholder_url == item.get_url():
                    # Route keeps /modules/<slug>/ directly for its real view (store-settings).
                    self.assertEqual(response.status_code, 200)
                    self.assertTemplateNotUsed(response, "module_placeholder.html")
                else:
                    self.assertEqual(response.status_code, 404)


class UiKitAndComponentTests(TestCase):
    def setUp(self):
        self.user = _create_user_with_roles("ui_user", roles=(ADMIN,))

    def test_ui_kit_renders_all_components(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("ui_kit"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "ui_kit.html")

        # Button variants (CSS classes + Vietnamese copy, no leftover English labels)
        for css_class in ("btn--primary", "btn--secondary", "btn--danger", "btn--link"):
            self.assertContains(response, css_class)
        for vn_label in ("Nút chính", "Nút phụ", "Cảnh báo / Xóa", "Dạng liên kết"):
            self.assertContains(response, vn_label)
        for en_label in ("Primary", "Secondary", "Danger", "field error", "empty state", "UI Kit"):
            self.assertNotContains(response, en_label)

        # All 4 message levels + dismiss control
        for css_class in ("alert--success", "alert--info", "alert--warning", "alert--error"):
            self.assertContains(response, css_class)
        self.assertContains(response, "data-dismiss-alert")

        # Display-only error form renders field errors, non-field error, and disabled submit
        self.assertContains(response, "Vui lòng nhập tên sách.")
        self.assertContains(response, "Đơn giá phải lớn hơn hoặc bằng 1.000 VNĐ.")
        self.assertContains(response, "Không thể lưu dữ liệu mẫu")
        self.assertContains(response, "Chỉ minh họa")
        self.assertFalse(response.context["sample_form"].is_bound)

        # Populated and empty tables
        self.assertContains(response, "Dế Mèn phiêu lưu ký")
        self.assertContains(response, "Chưa có phiếu nhập sách nào được ghi nhận.")

    def test_ui_kit_post_valid_sample_form_sets_success_message(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("ui_kit"),
            {
                "demo-book_title": "Lão Hạc",
                "demo-isbn": "978-604-1-99999-9",
                "demo-category": "van-hoc",
                "demo-price": "55000",
                "demo-note": "",
                "demo-is_active": "on",
            },
            follow=True,
        )
        self.assertRedirects(response, reverse("ui_kit"))
        self.assertContains(response, "Biểu mẫu mẫu hợp lệ")

    def test_ui_kit_post_invalid_sample_form_shows_errors_on_demo_form_only(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("ui_kit"),
            {
                "demo-book_title": "",
                "demo-isbn": "978-604-1-00001-1",
                "demo-category": "",
                "demo-price": "200",
                "demo-note": "Giữ lại ghi chú",
            },
        )
        self.assertEqual(response.status_code, 200)
        sample_form = response.context["sample_form"]
        self.assertTrue(sample_form.is_bound)
        self.assertIn("book_title", sample_form.errors)
        self.assertIn("category", sample_form.errors)
        self.assertIn("price", sample_form.errors)
        self.assertEqual(sample_form.non_field_errors(), [])
        self.assertContains(response, "Giữ lại ghi chú")
        self.assertContains(response, 'id="id_demo-book_title_error"')
        self.assertContains(response, 'id="id_demo-price_error"')

    def test_ui_kit_post_error_demo_does_not_affect_sample_form(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("ui_kit"),
            {
                "err-book_title": "Sách thử nghiệm",
                "err-isbn": "978-604",
                "err-category": "",
                "err-price": "500",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["sample_form"].is_bound)
        self.assertEqual(response.context["sample_form"].errors, {})
        self.assertEqual(
            response.context["error_form"]["book_title"].value(),
            "Sách thử nghiệm",
        )
        self.assertIn("category", response.context["error_form"].errors)

    def test_form_field_error_and_helptext_ids_match_aria_describedby(self):
        class SampleValidationForm(forms.Form):
            title = forms.CharField(
                label="Tiêu đề",
                help_text="Nhập tiêu đề.",
                error_messages={"required": "Thiếu tiêu đề."},
            )
            agree = forms.BooleanField(
                label="Đồng ý điều khoản",
                help_text="Bắt buộc chọn.",
                error_messages={"required": "Vui lòng đồng ý."},
            )

        form = SampleValidationForm(data={})
        self.assertFalse(form.is_valid())
        html = render_to_string(
            "components/form.html",
            {"form": form, "method": "get"},
        )
        self.assertIn('id="id_title_helptext"', html)
        self.assertIn('id="id_title_error"', html)
        self.assertIn('aria-describedby="id_title_helptext id_title_error"', html)
        self.assertIn('id="id_agree_helptext"', html)
        self.assertIn('id="id_agree_error"', html)
        self.assertIn('aria-describedby="id_agree_helptext id_agree_error"', html)

        # Only visible fields have errors: no empty form-level error summary box.
        self.assertNotIn("alert--error", html)

        # When auto_id is disabled, no dangling _error/_helptext ids are emitted.
        no_id_form = SampleValidationForm(data={}, auto_id=False)
        self.assertFalse(no_id_form.is_valid())
        no_id_html = render_to_string(
            "components/form.html",
            {"form": no_id_form, "method": "get"},
        )
        self.assertNotIn('id="_error"', no_id_html)
        self.assertNotIn('id="_helptext"', no_id_html)

    def test_form_component_shows_hidden_field_errors_in_summary(self):
        class HiddenFieldForm(forms.Form):
            token = forms.CharField(
                label="Mã xác thực",
                widget=forms.HiddenInput(),
                error_messages={"required": "Thiếu mã xác thực."},
            )
            raw_ref = forms.CharField(
                label="",
                widget=forms.HiddenInput(),
                error_messages={"required": "Thiếu mã tham chiếu."},
            )
            note = forms.CharField(label="Ghi chú", required=False)

        form = HiddenFieldForm(data={})
        self.assertFalse(form.is_valid())
        self.assertEqual(form.non_field_errors(), [])

        html = render_to_string(
            "components/form.html",
            {"form": form, "method": "get"},
        )
        self.assertIn("alert--error", html)
        self.assertIn("Mã xác thực: Thiếu mã xác thực.", html)
        self.assertIn("raw_ref: Thiếu mã tham chiếu.", html)

    def test_messages_component_non_dismissible_option(self):
        html = render_to_string(
            "components/messages.html",
            {
                "messages": [{"level_tag": "warning", "message": "Cố định"}],
                "dismissible": False,
            },
        )
        self.assertIn("alert--warning", html)
        self.assertIn("Cố định", html)
        self.assertNotIn("data-dismiss-alert", html)

    def test_design_system_tokens_contrast_overflow_and_reduced_motion(self):
        css = (settings.BASE_DIR / "static" / "css" / "style.css").read_text(encoding="utf-8")

        for token in (
            "--color-text-muted: #526077;",
            "--text-xs: 0.8125rem;",
            "--color-border-control: #7c8aa0;",
            "--control-height: 40px;",
            "--control-height-sm: 32px;",
        ):
            self.assertIn(token, css)

        # Mobile breakpoint raises control heights to 44px and controls to 16px text.
        mobile_match = re.search(
            r"@media\s*\(max-width:\s*639\.98px\)\s*\{([\s\S]*?)@media\s*\(prefers-reduced-motion",
            css,
        )
        self.assertIsNotNone(mobile_match)
        mobile_css = mobile_match.group(1)
        self.assertIn("--control-height: 44px;", mobile_css)
        self.assertIn("--control-height-sm: 44px;", mobile_css)
        self.assertIn("font-size: 1rem;", mobile_css)

        # .table-responsive contains absolute .sr-only children.
        table_resp = re.search(r"\.table-responsive\s*\{([^}]*)\}", css)
        self.assertIsNotNone(table_resp)
        self.assertIn("position: relative;", table_resp.group(1))
        self.assertIn("overflow-x: auto;", table_resp.group(1))

        # Textareas keep auto height while single-line controls & default .btn share --control-height.
        self.assertIn("height: var(--control-height);", css)
        btn_rule = re.search(r"\.btn\s*\{([^}]*)\}", css)
        self.assertIsNotNone(btn_rule)
        self.assertIn("height: var(--control-height);", btn_rule.group(1))
        btn_sm_rule = re.search(r"\.btn--sm\s*\{([^}]*)\}", css)
        self.assertIsNotNone(btn_sm_rule)
        self.assertIn("height: var(--control-height-sm);", btn_sm_rule.group(1))
        btn_lg_rule = re.search(r"\.btn--lg\s*\{([^}]*)\}", css)
        self.assertIsNotNone(btn_lg_rule)
        self.assertIn("height: auto;", btn_lg_rule.group(1))
        self.assertIn("min-height: 46px;", btn_lg_rule.group(1))

        # Shared .data-table cells retain original padding; shared .list-table tightens horizontally for dense lists.
        table_cell_rule = re.search(r"\.data-table th,\s*\.data-table td\s*\{([^}]*)\}", css)
        self.assertIsNotNone(table_cell_rule)
        self.assertIn("padding: 0.7rem var(--space-4);", table_cell_rule.group(1))
        list_table_cell_rule = re.search(r"\.list-table th,\s*\.list-table td\s*\{([^}]*)\}", css)
        self.assertIsNotNone(list_table_cell_rule)
        self.assertIn("padding: 0.65rem 0.75rem;", list_table_cell_rule.group(1))

        # Shared list filter bar aligns inputs and actions at the top so field errors never misalign controls.
        list_filter_rule = re.search(r"\.list-filter-bar\s*\{([^}]*)\}", css)
        self.assertIsNotNone(list_filter_rule)
        self.assertIn("align-items: flex-start;", list_filter_rule.group(1))
        list_filter_actions_rule = re.search(r"\.list-filter-bar__actions\s*\{([^}]*)\}", css)
        self.assertIsNotNone(list_filter_actions_rule)
        self.assertIn(
            "margin-top: calc(var(--filter-label-height) + var(--filter-label-gap));",
            list_filter_actions_rule.group(1),
        )

        # Shared mobile card table & filter bar rules live in one reusable block inside max-width: 639.98px.
        for marker in (
            ".list-filter-bar {",
            ".list-table-wrap {",
            ".list-table--cards thead {",
            ".list-table--cards tbody tr {",
            ".list-table--cards tbody td[data-label]::before {",
            ".list-table--cards tbody td[data-label] > .list-table__value {",
            ".list-table--cards tbody td[data-label] > .badge {",
            ".list-table--cards tbody td[data-label] > .role-badge-list {",
            ".list-table--cards tfoot tr {",
        ):
            self.assertIn(marker, mobile_css)

        # Unified mobile card alignment: label always left, short values right on one line,
        # stacked long-text cells rendered as block below their label, unlabeled badges left.
        card_data_cell_rule = re.search(
            r"\.list-table--cards tbody td\[data-label\]\s*\{([^}]*)\}",
            mobile_css,
        )
        self.assertIsNotNone(card_data_cell_rule)
        self.assertIn("grid-template-columns: auto minmax(0, 1fr);", card_data_cell_rule.group(1))
        self.assertIn("text-align: right;", card_data_cell_rule.group(1))
        card_label_rule = re.search(
            r"\.list-table--cards tbody td\[data-label\]::before\s*\{([^}]*)\}",
            mobile_css,
        )
        self.assertIsNotNone(card_label_rule)
        self.assertIn("text-align: left;", card_label_rule.group(1))
        self.assertNotIn(".list-table--cards tbody td[data-label].list-table__num", mobile_css)
        card_stack_rule = re.search(
            r"\.list-table--cards tbody td\[data-label\]\.list-table__stack\s*\{([^}]*)\}",
            mobile_css,
        )
        self.assertIsNotNone(card_stack_rule)
        self.assertIn("display: block;", card_stack_rule.group(1))
        self.assertIn("text-align: left;", card_stack_rule.group(1))
        card_status_rule = re.search(
            r"\.list-table--cards tbody td\.list-table__status\s*\{([^}]*)\}",
            mobile_css,
        )
        self.assertIsNotNone(card_status_rule)
        self.assertIn("text-align: left;", card_status_rule.group(1))

        # Card record links provide at least a 44px (--control-height-sm on phones) tap target.
        for selector in (
            r"\.list-table--cards tbody td\.list-table__primary > a\.list-table__link\s*\{([^}]*)\}",
            r"\.list-table--cards tbody td\[data-label\] \.list-table__value > a\.list-table__link\s*\{([^}]*)\}",
        ):
            tap_rule = re.search(selector, mobile_css)
            self.assertIsNotNone(tap_rule)
            self.assertIn("min-height: var(--control-height-sm);", tap_rule.group(1))

        # Desktop single-line action groups across all list pages (including customer, catalog, and accounts).
        desktop_actions_match = re.search(
            r"@media\s*\(min-width:\s*1024px\)\s*\{([\s\S]*?)\n\}",
            css,
        )
        self.assertIsNotNone(desktop_actions_match)
        desktop_actions_css = desktop_actions_match.group(1)
        self.assertRegex(
            desktop_actions_css,
            r"\.list-table__action-group\s*\{\s*flex-wrap:\s*nowrap;",
        )
        self.assertRegex(
            desktop_actions_css,
            r"\.list-table th\.list-table__actions,\s*\.list-table td\.list-table__actions\s*\{\s*width:\s*1%;",
        )
        self.assertNotIn("list-table__action-group--nowrap", css)

        modules_css = (settings.BASE_DIR / "static" / "css" / "modules.css").read_text(encoding="utf-8")
        self.assertRegex(
            modules_css,
            r"@media\s*\(min-width:\s*1024px\)\s*\{\s*\.table-action-group\s*\{\s*flex-wrap:\s*nowrap;",
        )

        # Source transaction codes stay whole while allowing description wrapping and preventing 375px overflow.
        source_code_rule = re.search(r"\.list-table__code--source\s*\{([^}]*)\}", css)
        self.assertIsNotNone(source_code_rule)
        self.assertIn("display: inline-block;", source_code_rule.group(1))
        self.assertIn("max-width: 100%;", source_code_rule.group(1))
        self.assertIn("white-space: nowrap;", source_code_rule.group(1))
        self.assertIn("overflow-x: auto;", source_code_rule.group(1))
        source_cell_rule = re.search(r"\.list-table__source\s*\{([^}]*)\}", css)
        self.assertIsNotNone(source_cell_rule)
        self.assertIn("overflow-wrap: break-word;", source_cell_rule.group(1))
        self.assertIn(".list-table--cards tbody td.list-table__source {", mobile_css)

        # Warning badge variant exists and keeps accessible contrast.
        warning_badge_rule = re.search(r"\.badge--warning\s*\{([^}]*)\}", css)
        self.assertIsNotNone(warning_badge_rule)
        self.assertIn("background-color: #fdf3c4;", warning_badge_rule.group(1))
        self.assertIn("color: var(--color-warning);", warning_badge_rule.group(1))

        # Book filter rows top-align inputs so inline field errors never lift controls out of alignment.
        primary_row_rule = re.search(r"\.book-filter-primary\s*\{([^}]*)\}", css)
        self.assertIsNotNone(primary_row_rule)
        self.assertIn("align-items: flex-start;", primary_row_rule.group(1))
        primary_actions_rule = re.search(r"\.book-filter-primary__actions\s*\{([^}]*)\}", css)
        self.assertIsNotNone(primary_actions_rule)
        self.assertIn(
            "margin-top: calc(var(--filter-label-height) + var(--filter-label-gap));",
            primary_actions_rule.group(1),
        )
        more_panel_rule = re.search(r"\.book-filters-more__panel\s*\{([^}]*)\}", css)
        self.assertIsNotNone(more_panel_rule)
        self.assertIn("align-items: flex-start;", more_panel_rule.group(1))

        textarea_rule = re.search(r"\.form-control-wrap textarea\s*\{([^}]*)\}", css)
        self.assertIsNotNone(textarea_rule)
        self.assertIn("height: auto;", textarea_rule.group(1))

        # prefers-reduced-motion disables transitions cleanly without hiding the sidebar.
        rm_match = re.search(
            r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{([\s\S]*)\}\s*$",
            css,
        )
        self.assertIsNotNone(rm_match)
        rm_css = rm_match.group(1)
        self.assertIn("--transition-base-duration: 0ms;", rm_css)
        self.assertIn("transition-delay: 0s !important;", rm_css)

        # WCAG AA contrast checks: text >= 4.5:1, control borders >= 3.0:1.
        def _rel_lum(hex_color: str) -> float:
            r, g, b = (int(hex_color[i : i + 2], 16) / 255.0 for i in (1, 3, 5))
            lin = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)

        def _contrast(c1: str, c2: str) -> float:
            l1, l2 = _rel_lum(c1), _rel_lum(c2)
            return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)

        for bg in ("#ffffff", "#f8fafc", "#f4f6f9"):
            self.assertGreaterEqual(_contrast("#526077", bg), 4.5)
        for bg in ("#ffffff", "#f8fafc"):
            self.assertGreaterEqual(_contrast("#7c8aa0", bg), 3.0)
        self.assertGreaterEqual(_contrast("#166534", "#ecfdf3"), 4.5)
        self.assertGreaterEqual(_contrast("#854d0e", "#fdf3c4"), 4.5)
        self.assertGreaterEqual(_contrast("#b91c1c", "#fef2f2"), 4.5)
        self.assertGreaterEqual(_contrast("#475569", "#e9edf2"), 4.5)

    def test_status_badge_component_variants_and_shorthands(self):
        cases = [
            ({"label": "Đang hợp tác", "variant": "success"}, '<span class="badge badge--dot badge--success">Đang hợp tác</span>'),
            ({"label": "Nháp", "variant": "warning"}, '<span class="badge badge--dot badge--warning">Nháp</span>'),
            ({"label": "Hết hàng", "variant": "danger"}, '<span class="badge badge--dot badge--danger">Hết hàng</span>'),
            ({"label": "Đã hủy", "variant": "neutral"}, '<span class="badge badge--dot badge--neutral">Đã hủy</span>'),
            ({"label": "Nháp", "badge_class": "badge--warning"}, '<span class="badge badge--dot badge--warning">Nháp</span>'),
            ({"label": "Đang hoạt động", "is_active": True}, '<span class="badge badge--dot badge--success">Đang hoạt động</span>'),
            ({"label": "Ngừng hoạt động", "is_active": False}, '<span class="badge badge--dot badge--neutral">Ngừng hoạt động</span>'),
            ({"label": "Đang sử dụng", "is_inactive": False}, '<span class="badge badge--dot badge--success">Đang sử dụng</span>'),
            ({"label": "Ngừng sử dụng", "is_inactive": True}, '<span class="badge badge--dot badge--neutral">Ngừng sử dụng</span>'),
            ({"label": "Chưa xác định", "variant": "unknown", "title": "Chưa có tồn"}, '<span class="badge badge--dot badge--neutral" title="Chưa có tồn">Chưa xác định</span>'),
        ]
        for ctx, expected in cases:
            with self.subTest(ctx=ctx):
                html = render_to_string("components/status_badge.html", ctx).strip()
                self.assertEqual(html, expected)

    def test_ui_kit_shows_warning_badge_list_card_pattern_and_frontend_docs(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("ui_kit"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")

        self.assertIn('<span class="badge badge--dot badge--success">Đang kinh doanh</span>', html)
        self.assertIn('<span class="badge badge--dot badge--warning">Nháp</span>', html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng kinh doanh</span>', html)
        self.assertIn('<span class="badge badge--dot badge--danger">Hết hàng</span>', html)
        self.assertNotIn("Sắp hết", html)

        # List/card pattern demonstration with filter bar, primary cells, ARIA roles, and data-labels.
        self.assertIn("list-filter-bar", html)
        self.assertIn("list-results-card", html)
        self.assertIn("list-table--cards", html)
        self.assertIn("list-table__primary", html)
        self.assertIn('role="table"', html)
        self.assertIn('role="columnheader"', html)
        self.assertIn('role="cell"', html)
        self.assertIn('data-label="Giá trị"', html)

        guide = (settings.BASE_DIR / "docs" / "frontend.md").read_text(encoding="utf-8")
        self.assertIn("status_badge.html", guide)
        self.assertIn(".list-filter-bar", guide)
        self.assertIn(".list-table--cards", guide)
        self.assertIn("data-label", guide)

    def test_pagination_component_numbered_ellipsis_current_and_single_page(self):
        from django.core.paginator import Paginator

        # Single page renders nothing.
        single_page = Paginator(list(range(5)), 20).page(1)
        self.assertEqual(
            render_to_string("components/pagination.html", {"page_obj": single_page}).strip(),
            "",
        )

        # Multi-page renders Trước/Sau, ellipsis, preserved filters, and non-button current page.
        paginator = Paginator(list(range(240)), 20)
        page6 = paginator.page(6)
        html = render_to_string(
            "components/pagination.html",
            {
                "page_obj": page6,
                "query_string": "q=sach&trang_thai=DANG_HOAT_DONG",
                "label": "Phân trang thử nghiệm",
            },
        )
        self.assertIn('<nav class="pagination" aria-label="Phân trang thử nghiệm">', html)
        self.assertIn(">Trước</a>", html)
        self.assertIn(">Sau</a>", html)
        self.assertIn("q=sach&amp;trang_thai=DANG_HOAT_DONG&amp;page=5", html)
        self.assertIn("q=sach&amp;trang_thai=DANG_HOAT_DONG&amp;page=7", html)
        self.assertIn("pagination__ellipsis", html)
        self.assertIn(
            '<span class="pagination__item pagination__item--current" aria-current="page">6</span>',
            html,
        )
        self.assertNotIn("<button", html)

        # First page disables Trước; last page disables Sau.
        p1_html = render_to_string("components/pagination.html", {"page_obj": paginator.page(1)})
        self.assertIn('pagination__item--disabled" aria-disabled="true">Trước</span>', p1_html)
        self.assertIn(">Sau</a>", p1_html)
        last_html = render_to_string("components/pagination.html", {"page_obj": paginator.page(12)})
        self.assertIn(">Trước</a>", last_html)
        self.assertIn('pagination__item--disabled" aria-disabled="true">Sau</span>', last_html)

        # No template should retain duplicated legacy book-pagination markup.
        templates_dir = settings.BASE_DIR / "templates"
        for tpl in templates_dir.rglob("*.html"):
            self.assertNotIn(
                "book-pagination",
                tpl.read_text(encoding="utf-8"),
                f"Legacy pagination markup left in {tpl}",
            )

    def test_post_form_error_summary_links_count_non_field_and_single_alert(self):
        class PostSummaryForm(forms.Form):
            title = forms.CharField(label="Tên sách", error_messages={"required": "Vui lòng nhập tên sách."})
            price = forms.IntegerField(label="Giá bán", min_value=1, error_messages={"min_value": "Giá phải > 0."})
            agree = forms.BooleanField(label="Đồng ý", error_messages={"required": "Cần đồng ý."})

        form = PostSummaryForm(data={"title": "", "price": "-5"})
        self.assertFalse(form.is_valid())
        form.add_error(None, "Lỗi tổng quát của biểu mẫu.")

        html = render_to_string(
            "components/form.html",
            {"form": form, "method": "post", "csrf_token": "tok"},
        )
        self.assertIn("Vui lòng kiểm tra 3 mục bên dưới", html)
        self.assertIn("Lỗi tổng quát của biểu mẫu.", html)
        self.assertIn('href="#id_title"', html)
        self.assertIn('href="#id_price"', html)
        self.assertIn('href="#id_agree"', html)
        self.assertIn('role="group"', html)
        self.assertIn('aria-labelledby="form-error-summary-title"', html)
        self.assertIn('tabindex="-1"', html)
        self.assertIn("data-error-summary-autofocus", html)
        # Summary appears before visible fields, inline errors stay, and adds no duplicate role="alert".
        self.assertLess(html.index("error-summary"), html.index("ui-form__fields"))
        self.assertIn('id="id_title_error"', html)
        self.assertIn('value="-5"', html)
        self.assertEqual(html.count('role="alert"'), 0)

    def test_error_summary_links_checkbox_radio_groups_and_custom_widgets(self):
        from apps.books.forms import CategoryMultiSelectWidget, RepeatableCatalogSelect

        class GroupWidgetsForm(forms.Form):
            roles = forms.MultipleChoiceField(
                label="Vai trò",
                choices=[("admin", "Quản trị"), ("sales", "Bán hàng")],
                widget=forms.CheckboxSelectMultiple,
                error_messages={"required": "Chọn vai trò."},
            )
            grouped_roles = forms.MultipleChoiceField(
                label="Nhóm vai trò",
                choices=[("Nhóm 1", [("a", "A"), ("b", "B")])],
                widget=forms.CheckboxSelectMultiple,
                error_messages={"required": "Chọn nhóm."},
            )
            priority = forms.ChoiceField(
                label="Mức ưu tiên",
                choices=[("1", "Cao"), ("2", "Thấp")],
                widget=forms.RadioSelect,
                error_messages={"required": "Chọn mức ưu tiên."},
            )
            categories = forms.MultipleChoiceField(
                label="Thể loại",
                choices=[("tl1", "Văn học")],
                widget=CategoryMultiSelectWidget(),
                error_messages={"required": "Chọn thể loại."},
            )
            authors = forms.MultipleChoiceField(
                label="Tác giả",
                choices=[("tg1", "Tô Hoài")],
                widget=RepeatableCatalogSelect(
                    item_label="Tác giả",
                    add_label="Thêm tác giả",
                    remove_label="Xóa tác giả",
                    empty_label="— Chọn —",
                    placeholder="Tìm...",
                    duplicate_message="Trùng {name}",
                ),
                error_messages={"required": "Chọn tác giả."},
            )

        form = GroupWidgetsForm(data={})
        self.assertFalse(form.is_valid())
        html = render_to_string(
            "components/form.html",
            {"form": form, "method": "post", "csrf_token": "tok"},
        )
        self.assertIn("Vui lòng kiểm tra 5 mục bên dưới", html)
        # CheckboxSelectMultiple & RadioSelect link to the first option input, not the div wrapper.
        self.assertIn('href="#id_roles_0"', html)
        self.assertNotIn('href="#id_roles"', html)
        self.assertIn('id="id_roles_0"', html)
        self.assertIn('href="#id_grouped_roles_0_0"', html)
        self.assertIn('id="id_grouped_roles_0_0"', html)
        self.assertIn('href="#id_priority_0"', html)
        self.assertNotIn('href="#id_priority"', html)
        self.assertIn('id="id_priority_0"', html)
        # Custom book widgets continue targeting their focusable controls.
        self.assertIn('href="#id_categories_trigger"', html)
        self.assertIn('id="id_categories_trigger"', html)
        self.assertIn('href="#id_authors_0"', html)
        self.assertIn('id="id_authors_0"', html)

    def test_login_keeps_simple_error_message_without_error_summary(self):
        user = _create_user_with_roles("login_err_user", roles=(SALES,), password="Password@123")
        bad_pw = self.client.post(
            reverse("login"),
            {"username": user.username, "password": "WrongPassword!"},
        )
        self.assertEqual(bad_pw.status_code, 200)
        self.assertContains(bad_pw, "Tên đăng nhập hoặc mật khẩu không đúng")
        self.assertNotContains(bad_pw, "data-error-summary")

        empty_res = self.client.post(reverse("login"), {"username": "", "password": ""})
        self.assertEqual(empty_res.status_code, 200)
        self.assertNotContains(empty_res, "data-error-summary")
        self.assertContains(empty_res, "Vui lòng nhập tên đăng nhập.")

    def test_ui_kit_invalid_sample_form_renders_single_alert_summary(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("ui_kit"),
            {
                "demo-book_title": "",
                "demo-isbn": "978-604-1-00001-1",
                "demo-category": "",
                "demo-price": "200",
                "demo-note": "Giữ lại",
            },
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("Vui lòng kiểm tra 3 mục bên dưới", html)
        self.assertIn('href="#id_demo-book_title"', html)
        self.assertIn('href="#id_demo-category"', html)
        self.assertIn('href="#id_demo-price"', html)
        # Only sample_form's error summary requests autofocus; static error_form uses role="region".
        self.assertEqual(html.count("data-error-summary-autofocus"), 1)
        self.assertIn("btn--danger-outline", html)


@override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
class ErrorPagesTests(TestCase):
    def test_404_renders_for_anonymous_and_authenticated_users(self):
        anon_res = self.client.get("/duong-dan-khong-ton-tai/")
        self.assertEqual(anon_res.status_code, 404)
        self.assertTemplateUsed(anon_res, "404.html")
        self.assertContains(anon_res, "Không tìm thấy trang", status_code=404)
        self.assertContains(anon_res, reverse("dashboard"), status_code=404)

        user = _create_user_with_roles("err_user", roles=(SALES,))
        self.client.force_login(user)
        auth_res = self.client.get("/duong-dan-khong-ton-tai/")
        self.assertEqual(auth_res.status_code, 404)
        self.assertTemplateUsed(auth_res, "404.html")
        self.assertContains(auth_res, reverse("dashboard"), status_code=404)

    def test_403_renders_with_vietnamese_text_and_dashboard_link(self):
        user = _create_user_with_roles("err_sales", roles=(SALES,))
        self.client.force_login(user)
        res = self.client.get(reverse("module_placeholder", kwargs={"slug": "reports"}))
        self.assertEqual(res.status_code, 403)
        self.assertTemplateUsed(res, "403.html")
        self.assertContains(res, "Không có quyền truy cập", status_code=403)
        self.assertContains(res, reverse("dashboard"), status_code=403)

    def test_error_templates_render_with_empty_context(self):
        html_403 = render_to_string("403.html", {})
        html_404 = render_to_string("404.html", {})
        self.assertIn("Không có quyền truy cập", html_403)
        self.assertIn(reverse("dashboard"), html_403)
        self.assertIn("Không tìm thấy trang", html_404)
        self.assertIn(reverse("dashboard"), html_404)


class AuditLogModelAndAdminTests(TestCase):
    def setUp(self):
        self.admin_user = _create_user_with_roles(
            "audit_admin", roles=(ADMIN,), is_staff=True, is_superuser=True
        )

    def test_record_audit_log_persists_json_and_protects_user(self):
        import json

        from django.db.models.deletion import ProtectedError

        from apps.common.models import NhatKyThaoTac, record_audit_log

        entry = record_audit_log(
            loai_doi_tuong="Sach",
            ma_doi_tuong="S000001",
            hanh_dong="NGUNG_KINH_DOANH",
            ly_do="Hết bản quyền",
            du_lieu_truoc={"trang_thai_kinh_doanh": "DANG_KINH_DOANH"},
            du_lieu_sau={"trang_thai_kinh_doanh": "NGUNG_KINH_DOANH"},
            tai_khoan=self.admin_user,
        )
        self.assertEqual(NhatKyThaoTac._meta.db_table, "nhat_ky_thao_tac")
        self.assertTrue(entry.ma_nhat_ky.startswith("NK"))
        self.assertEqual(
            json.loads(entry.du_lieu_truoc),
            {"trang_thai_kinh_doanh": "DANG_KINH_DOANH"},
        )
        self.assertEqual(
            json.loads(entry.du_lieu_sau),
            {"trang_thai_kinh_doanh": "NGUNG_KINH_DOANH"},
        )
        self.assertEqual(entry.tai_khoan_id, self.admin_user.pk)
        self.assertIsNotNone(entry.thoi_diem)

        second = record_audit_log(
            loai_doi_tuong="Sach",
            ma_doi_tuong="S000002",
            hanh_dong="XOA",
            tai_khoan=self.admin_user,
        )
        self.assertNotEqual(entry.ma_nhat_ky, second.ma_nhat_ky)

        with self.assertRaises(ProtectedError):
            self.admin_user.delete()

    def test_audit_log_registered_read_only_in_admin(self):
        from django.contrib import admin
        from django.test import RequestFactory

        from apps.common.models import NhatKyThaoTac

        self.assertIn(NhatKyThaoTac, admin.site._registry)
        model_admin = admin.site._registry[NhatKyThaoTac]
        request = RequestFactory().get("/admin/")
        request.user = self.admin_user
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))


class QueryHelperTests(TestCase):
    def test_clean_positive_int_and_page(self):
        from apps.common.query import clean_positive_int, clean_positive_page

        self.assertEqual(clean_positive_int("1"), "1")
        self.assertEqual(clean_positive_int(" 42 "), "42")
        for bad in (None, "", "0", "-1", "abc", "١٢٣", "1\x00", "9999999999"):
            self.assertEqual(clean_positive_int(bad), "")

        self.assertEqual(clean_positive_page("1"), "")
        self.assertEqual(clean_positive_page("2"), "2")
        self.assertEqual(clean_positive_page("١٢"), "")

    def test_clean_date_accepts_dmy_and_iso_and_rejects_invalid(self):
        from datetime import date
        from apps.common.query import clean_date

        self.assertEqual(clean_date("27/12/2026"), date(2026, 12, 27))
        self.assertEqual(clean_date(" 2026-12-27 "), date(2026, 12, 27))
        self.assertEqual(clean_date("01/01/0001"), date(1, 1, 1))
        self.assertEqual(clean_date("31/12/9999"), date(9999, 12, 31))
        for bad in (None, "", "   ", "31/02/2026", "2026-02-30", "1/12/2026", "abc", "٢٧/١٢/٢٠٢٦"):
            with self.subTest(bad=bad):
                self.assertIsNone(clean_date(bad))


class SharedDateTimeFieldTests(TestCase):
    def test_dmy_date_field_renders_dmy_accepts_dmy_and_iso_and_validates(self):
        from datetime import date
        from apps.common.forms import DmyDateField

        class SampleDateForm(forms.Form):
            ngay = DmyDateField(label="Ngày thử nghiệm")

        initial_form = SampleDateForm(initial={"ngay": date(2026, 12, 27)})
        html = render_to_string("components/form_field.html", {"field": initial_form["ngay"]})
        self.assertIn('type="text"', html)
        self.assertNotIn('type="date"', html)
        self.assertIn('data-date-picker="dmy"', html)
        self.assertIn('placeholder="dd/mm/yyyy"', html)
        self.assertNotIn('inputmode="numeric"', html)
        self.assertNotIn('inputmode="decimal"', html)
        self.assertIn('value="27/12/2026"', html)
        self.assertIn('<label class="form-label" for="id_ngay">', html)
        self.assertIn('<span class="form-required" aria-hidden="true"> *</span>', html)

        # Year < 1000 still formats with 4-digit year.
        min_form = SampleDateForm(initial={"ngay": date(1, 1, 1)})
        self.assertIn('value="01/01/0001"', str(min_form["ngay"]))

        for raw, expected in (("27/12/2026", date(2026, 12, 27)), ("2026-12-27", date(2026, 12, 27))):
            with self.subTest(raw=raw):
                valid_form = SampleDateForm(data={"ngay": raw})
                self.assertTrue(valid_form.is_valid())
                self.assertEqual(valid_form.cleaned_data["ngay"], expected)

        for bad in ("31/02/2026", "2026-02-30", "abc", "12/20/2026", "1/12/2026"):
            with self.subTest(bad=bad):
                bad_form = SampleDateForm(data={"ngay": bad})
                self.assertFalse(bad_form.is_valid())
                self.assertEqual(
                    bad_form.errors["ngay"],
                    ["Vui lòng nhập ngày theo dạng ngày/tháng/năm, ví dụ 25/12/2026."],
                )
                err_html = render_to_string("components/form_field.html", {"field": bad_form["ngay"]})
                self.assertIn(f'value="{bad}"', err_html)
                self.assertIn('aria-invalid="true"', err_html)
                self.assertIn('aria-describedby="id_ngay_error"', err_html)

    def test_time24_field_hm_and_hms_rendering_and_validation(self):
        from datetime import time
        from apps.common.forms import Time24Field

        class SampleTimeForm(forms.Form):
            hm = Time24Field(label="Giờ ngắn")
            hms = Time24Field(label="Giờ chi tiết", allow_seconds=True)

        init_form = SampleTimeForm(initial={"hm": time(17, 0), "hms": time(8, 1, 10)})
        hm_html = render_to_string("components/form_field.html", {"field": init_form["hm"]})
        hms_html = render_to_string("components/form_field.html", {"field": init_form["hms"]})
        self.assertIn('type="text"', hm_html)
        self.assertNotIn('type="time"', hm_html)
        self.assertNotIn('inputmode="numeric"', hm_html)
        self.assertNotIn('inputmode="decimal"', hm_html)
        self.assertIn('value="17:00"', hm_html)
        self.assertNotIn("PM", hm_html)
        self.assertIn('type="text"', hms_html)
        self.assertNotIn('type="time"', hms_html)
        self.assertNotIn('inputmode="numeric"', hms_html)
        self.assertNotIn('inputmode="decimal"', hms_html)
        self.assertIn('value="08:01:10"', hms_html)

        valid = SampleTimeForm(data={"hm": "17:00", "hms": "17:00"})
        self.assertTrue(valid.is_valid())
        self.assertEqual(valid.cleaned_data["hm"], time(17, 0))
        self.assertEqual(valid.cleaned_data["hms"], time(17, 0, 0))

        valid_sec = SampleTimeForm(data={"hm": "08:00", "hms": "08:01:10"})
        self.assertTrue(valid_sec.is_valid())
        self.assertEqual(valid_sec.cleaned_data["hms"], time(8, 1, 10))

        for bad_hm in ("25:00", "24:00", "abc", "05:00 PM", "08:01:10"):
            with self.subTest(bad_hm=bad_hm):
                f = SampleTimeForm(data={"hm": bad_hm, "hms": "08:00"})
                self.assertFalse(f.is_valid())
                self.assertEqual(
                    f.errors["hm"],
                    [
                        "Định dạng giờ không hợp lệ. "
                        "Vui lòng nhập theo HH:MM (24 giờ, ví dụ 17:00)."
                    ],
                )

        for bad_hms in ("25:00", "08:01:60", "abc", "05:00 PM"):
            with self.subTest(bad_hms=bad_hms):
                f = SampleTimeForm(data={"hm": "08:00", "hms": bad_hms})
                self.assertFalse(f.is_valid())
                self.assertEqual(
                    f.errors["hms"],
                    [
                        "Định dạng giờ không hợp lệ. "
                        "Vui lòng nhập theo HH:MM hoặc HH:MM:SS "
                        "(24 giờ, ví dụ 17:00 hoặc 08:01:10)."
                    ],
                )

