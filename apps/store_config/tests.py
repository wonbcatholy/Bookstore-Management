from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse

from apps.accounts.roles import ADMIN, SALES

from .models import StoreConfig, StoreConfigChange


class StoreSettingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_user(username="manager")
        cls.admin.groups.add(Group.objects.get(name=ADMIN))
        cls.sales = get_user_model().objects.create_user(username="cashier")
        cls.sales.groups.add(Group.objects.get(name=SALES))

    def setUp(self):
        self.url = reverse("store_settings")
        self.client.force_login(self.admin)
        self.values = {
            "revision": "0",
            "name": "Nhà sách A",
            "address": "12 Đường Sách",
            "phone": "0123456789",
            "amount_per_point": "10000",
            "attendance_start": "08:00",
            "attendance_end": "18:00",
            "invoice_note": "Cảm ơn quý khách.",
        }

    def test_save_records_history_and_snapshots_keep_previous_values(self):
        self.assertContains(self.client.get(self.url), "thiết lập cấu hình lần đầu")
        self.assertRedirects(self.client.post(self.url, self.values), self.url)
        snapshot = StoreConfig.objects.get().sales_snapshot()

        response = self.client.post(self.url, {
            **self.values, "revision": "1", "name": "Nhà sách B", "amount_per_point": "5000",
        })
        self.assertRedirects(response, self.url)
        history = StoreConfigChange.objects.first()
        self.assertEqual(history.actor, self.admin)
        self.assertEqual(history.changes["Tên cửa hàng"], {
            "before": "Nhà sách A", "after": "Nhà sách B",
        })
        self.assertEqual(snapshot["amount_per_point"], 10000)
        self.assertEqual(snapshot["invoice_print"]["name"], "Nhà sách A")
        self.assertEqual(StoreConfig.objects.get().sales_snapshot()["amount_per_point"], 5000)
        self.assertContains(self.client.get(self.url), "Nhà sách A")

    def test_invalid_or_unsupported_values_leave_configuration_unchanged(self):
        for invalid in (
            {"name": " "}, {"phone": "012abc6789"}, {"amount_per_point": "0"},
            {"attendance_end": "07:00"}, {"attendance_start": "08:00:59"},
            {"unsupported": "value"}, {"delete": "1"},
        ):
            with self.subTest(invalid=invalid):
                response = self.client.post(self.url, {**self.values, **invalid})
                self.assertTrue(response.context["form"].errors)
                self.assertEqual(StoreConfig.objects.get().revision, 0)
        self.assertFalse(StoreConfigChange.objects.exists())

    def test_requires_active_admin_for_reads_and_writes(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.sales)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.values).status_code, 403)
        self.assertEqual(StoreConfig.objects.get().revision, 0)

    def test_stale_update_cannot_overwrite_config(self):
        self.client.post(self.url, self.values)
        response = self.client.post(self.url, {**self.values, "name": "Tên cũ"})
        self.assertContains(response, "Hãy tải lại trang")
        self.assertEqual(StoreConfig.objects.get().name, self.values["name"])
        self.assertEqual(StoreConfigChange.objects.count(), 1)

    def test_failed_history_insert_rolls_back_configuration(self):
        with patch.object(StoreConfigChange.objects, "create", side_effect=DatabaseError):
            with self.assertLogs("apps.store_config.views", level="ERROR"):
                response = self.client.post(self.url, self.values)
        self.assertContains(response, "Chưa lưu được cấu hình")
        self.assertEqual(StoreConfig.objects.get().revision, 0)
        self.assertFalse(StoreConfigChange.objects.exists())

    def test_bad_inputs_and_pagination_never_500_and_keep_form_values(self):
        for bad_page in ("abc", "-1", "0", "99999999999999999999", "9" * 5000):
            with self.subTest(page=bad_page[:20]):
                self.assertEqual(self.client.get(self.url, {"page": bad_page}).status_code, 200)

        res = self.client.post(
            self.url,
            {**self.values, "name": "Nhà sách Giữ Giá Trị", "phone": "abc"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "data-error-summary")
        self.assertContains(res, 'value="Nhà sách Giữ Giá Trị"')
        self.assertContains(res, 'value="abc"')

        res_bad_rev = self.client.post(
            self.url,
            {**self.values, "revision": "not-a-number"},
        )
        self.assertEqual(res_bad_rev.status_code, 200)
        self.assertTrue(res_bad_rev.context["form"].errors)
        self.assertEqual(StoreConfig.objects.get().revision, 0)

    def test_settings_page_uses_shared_components_and_mobile_cards(self):
        self.client.post(self.url, self.values)
        res = self.client.get(self.url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "list-table--cards")
        self.assertContains(res, 'role="table"')
        self.assertNotContains(res, "onsubmit=")
        active_slugs = [
            item["slug"]
            for section in res.context["nav_sections"]
            for item in section["items"]
            if item["is_active"]
        ]
        self.assertEqual(active_slugs, ["store-settings"])

    def test_attendance_time_inputs_use_24h_text_format_and_vietnamese_errors(self):
        expected_time_error = (
            "Định dạng giờ không hợp lệ. Vui lòng nhập theo HH:MM (24 giờ, ví dụ 17:00)."
        )

        res_save = self.client.post(
            self.url,
            {**self.values, "attendance_start": "08:00", "attendance_end": "17:00"},
        )
        self.assertRedirects(res_save, self.url)

        res_get = self.client.get(self.url)
        self.assertEqual(res_get.status_code, 200)
        self.assertNotContains(res_get, 'type="time"')
        self.assertContains(res_get, 'name="attendance_start"')
        self.assertContains(res_get, 'value="08:00"')
        self.assertContains(res_get, 'value="17:00"')
        self.assertNotContains(res_get, "05:00 PM")

        for field_name, bad_val in (
            ("attendance_start", "25:00"),
            ("attendance_end", "abc"),
            ("attendance_end", "05:00 PM"),
            ("attendance_start", "08:00:59"),
        ):
            with self.subTest(field=field_name, bad_val=bad_val):
                res_bad = self.client.post(
                    self.url,
                    {**self.values, "revision": "1", field_name: bad_val},
                )
                self.assertEqual(res_bad.status_code, 200)
                self.assertEqual(
                    res_bad.context["form"].errors[field_name],
                    [expected_time_error],
                )
                self.assertContains(res_bad, f'id="id_{field_name}_error"')
                self.assertContains(res_bad, f'href="#id_{field_name}"')
                self.assertContains(res_bad, f'value="{bad_val}"')
                self.assertEqual(StoreConfig.objects.get().revision, 1)
