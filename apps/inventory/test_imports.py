"""Tests for CN10 – Quản lý phiếu nhập sách."""

from collections import defaultdict
from datetime import date, datetime, timedelta
from io import StringIO
import json
import re
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import CommandError, call_command
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.books.models import NhaXuatBan, Sach, TrangThaiKinhDoanh
from apps.books.services import (
    BookDeleteBlockedError,
    compute_book_delete_token,
    delete_book,
)
from apps.common.models import NhatKyThaoTac
from apps.inventory import services as inventory_services
from apps.inventory.import_services import (
    ALREADY_CANCELLED_MESSAGE,
    ALREADY_CONFIRMED_MESSAGE,
    AUDIT_ACTION_CANCEL,
    AUDIT_ACTION_CONFIRM,
    AUDIT_ACTION_CREATE,
    AUDIT_ACTION_UPDATE,
    AUDIT_OBJECT_IMPORT,
    BOOK_NOT_FOUND_ERROR_MESSAGE,
    CANCELLED_CONFIRM_MESSAGE,
    CONFIRM_LINES_REQUIRED_MESSAGE,
    CONFIRM_STALE_REASON_MESSAGE,
    CONFIRM_SUPPLIER_INACTIVE_MESSAGE,
    CONFIRM_SUPPLIER_REQUIRED_MESSAGE,
    CONFIRMED_IMMUTABLE_MESSAGE,
    DUPLICATE_BOOK_ERROR_MESSAGE,
    EMPTY_RECEIPTS_MESSAGE,
    INVALID_DATE_FORMAT_MESSAGE,
    INVALID_DATE_RANGE_MESSAGE,
    MAX_IMPORT_LINES,
    MAX_IMPORT_LINES_ERROR_MESSAGE,
    NO_MATCH_RECEIPTS_MESSAGE,
    NOT_DRAFT_EDIT_MESSAGE,
    RECEIPT_NOT_FOUND_MESSAGE,
    RECEIPT_STALE_MESSAGE,
    SUPPLIER_INACTIVE_ERROR_MESSAGE,
    SUPPLIER_NOT_FOUND_ERROR_MESSAGE,
    ImportLineInput,
    ImportLinesValidationError,
    ImportReceiptAlreadyCancelledError,
    ImportReceiptAlreadyConfirmedError,
    ImportReceiptConfirmedError,
    ImportReceiptConfirmFailedError,
    ImportReceiptConfirmStaleError,
    ImportReceiptConfirmValidationError,
    ImportReceiptNotDraftError,
    ImportReceiptStaleError,
    ImportSupplierError,
    cancel_import_receipt,
    compute_receipt_confirm_token,
    compute_receipt_version_token,
    confirm_import_receipt,
    create_import_receipt,
    format_user_display_name,
    generate_next_import_code,
    update_import_receipt,
)
from apps.inventory.models import (
    ChiTietPhieuNhap,
    NhaCungCap,
    PhieuNhap,
    TrangThaiHopTac,
    TrangThaiPhieuNhap,
)
from apps.inventory.supplier_services import (
    SupplierDeleteBlockedError,
    TaxCodeLockedError,
    compute_supplier_delete_token,
    compute_supplier_identity_token,
    delete_supplier,
    has_business_references,
    update_supplier,
)
from apps.staff.models import Employee

User = get_user_model()
LOCAL_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def _confirm_receipt(receipt: PhieuNhap, user) -> PhieuNhap:
    refreshed = PhieuNhap.objects.select_related("ma_nha_cung_cap").get(pk=receipt.pk)
    token = compute_receipt_confirm_token(refreshed)
    return confirm_import_receipt(refreshed.pk, user=user, expected_token=token)


def _make_user(username: str, roles=(), *, is_superuser: bool = False, is_staff: bool = False, **extra):
    if is_superuser:
        user = User.objects.create_superuser(
            username=username,
            email=f"{username}@example.com",
            password="Password@123",
            **extra,
        )
    else:
        user = User.objects.create_user(
            username=username,
            password="Password@123",
            is_staff=is_staff,
            **extra,
        )
    for role in roles:
        user.groups.add(Group.objects.get(name=role))
    return user


def _formset_post(
    rows: list[tuple[str, str, str]],
    *,
    ma_nha_cung_cap: str = "",
    ghi_chu: str = "",
    version_token: str | None = None,
    extra: dict | None = None,
) -> dict[str, str]:
    payload = {
        "ma_nha_cung_cap": ma_nha_cung_cap,
        "ghi_chu": ghi_chu,
        "lines-TOTAL_FORMS": str(len(rows)),
        "lines-INITIAL_FORMS": "0",
        "lines-MIN_NUM_FORMS": "0",
        "lines-MAX_NUM_FORMS": "1000",
    }
    if version_token is not None:
        payload["version_token"] = version_token
    for idx, (book_code, qty, price) in enumerate(rows):
        payload[f"lines-{idx}-ma_sach"] = book_code
        payload[f"lines-{idx}-so_luong"] = qty
        payload[f"lines-{idx}-don_gia_nhap"] = price
    if extra:
        payload.update(extra)
    return payload


class ImportTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin_user = _make_user(
            "imp_admin", roles=(ADMIN,), first_name="Quản", last_name="Trị"
        )
        cls.superuser = _make_user("imp_super", is_superuser=True)
        cls.inv_user = _make_user(
            "imp_inv", roles=(INVENTORY,), first_name="Kho", last_name="Một"
        )
        cls.inv_employee = Employee.objects.create(
            full_name="Nguyễn Văn Thủ Kho",
            phone="0901234567",
            hire_date=date(2025, 1, 10),
            user=cls.inv_user,
        )
        cls.sales_user = _make_user("imp_sales", roles=(SALES,))
        cls.no_role_user = _make_user("imp_norole")
        cls.plain_inv_user = _make_user("imp_plain", roles=(INVENTORY,))

        cls.publisher = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB01",
            ten_nha_xuat_ban="NXB Trẻ",
        )
        cls.book1 = Sach.objects.create(
            ma_sach="S000001",
            isbn="9786041000001",
            ten_sach="Đắc Nhân Tâm",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=86000,
            nha_xuat_ban=cls.publisher,
        )
        cls.book2 = Sach.objects.create(
            ma_sach="S000002",
            isbn="9786041000002",
            ten_sach="Nhà Giả Kim",
            nam_xuat_ban=2023,
            gia_ban_hien_hanh=79000,
            nha_xuat_ban=cls.publisher,
        )
        cls.discontinued_book = Sach.objects.create(
            ma_sach="S000003",
            isbn="9786041000003",
            ten_sach="Sách Ngừng Bán",
            nam_xuat_ban=2020,
            gia_ban_hien_hanh=50000,
            trang_thai_kinh_doanh=TrangThaiKinhDoanh.NGUNG_KINH_DOANH,
            nha_xuat_ban=cls.publisher,
        )

        cls.supplier_active = NhaCungCap.objects.create(
            ma_nha_cung_cap="NCC01",
            ten_nha_cung_cap="Công ty Fahasa",
            so_dien_thoai="0911111111",
            dia_chi="60 Lê Lợi, Q1",
            ma_so_thue="0301234567",
            trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC,
        )
        cls.supplier_active_2 = NhaCungCap.objects.create(
            ma_nha_cung_cap="NCC02",
            ten_nha_cung_cap="Công ty Nhã Nam",
            so_dien_thoai="0922222222",
            dia_chi="59 Đỗ Quang, Hà Nội",
            ma_so_thue="0101234567",
            trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC,
        )
        cls.supplier_inactive = NhaCungCap.objects.create(
            ma_nha_cung_cap="NCC03",
            ten_nha_cung_cap="NCC Cũ Đã Ngừng",
            so_dien_thoai="0933333333",
            dia_chi="12 Nguyễn Huệ",
            ma_so_thue="0309999999",
            trang_thai_hop_tac=TrangThaiHopTac.NGUNG_HOP_TAC,
        )
        cls.supplier_inactive_2 = NhaCungCap.objects.create(
            ma_nha_cung_cap="NCC04",
            ten_nha_cung_cap="NCC Ngừng Thứ Hai",
            so_dien_thoai="0944444444",
            dia_chi="34 Hai Bà Trưng",
            trang_thai_hop_tac=TrangThaiHopTac.NGUNG_HOP_TAC,
        )


class ImportModelCodeAndDisplayTests(ImportTestBase):
    def test_table_names_status_constant_and_relations(self):
        self.assertEqual(PhieuNhap._meta.db_table, "phieu_nhap")
        self.assertEqual(ChiTietPhieuNhap._meta.db_table, "chi_tiet_phieu_nhap")
        self.assertEqual(
            TrangThaiPhieuNhap.DA_XAC_NHAN,
            inventory_services.TRANG_THAI_PHIEU_DA_XAC_NHAN,
        )
        self.assertEqual(
            PhieuNhap._meta.get_field("ma_nha_cung_cap").remote_field.related_name,
            "phieu_nhap",
        )
        self.assertEqual(
            PhieuNhap._meta.get_field("nguoi_lap").remote_field.related_name,
            "phieu_nhap_da_lap",
        )
        cancel_rel = PhieuNhap._meta.get_field("nguoi_huy").remote_field.related_name
        self.assertNotEqual(cancel_rel, "+")
        self.assertEqual(
            ChiTietPhieuNhap._meta.get_field("ma_sach").remote_field.related_name,
            "chi_tiet_phieu_nhap",
        )

    def test_database_constraints_enforced(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PhieuNhap.objects.create(
                    ma_phieu_nhap="PN90",
                    trang_thai="INVALID",
                    nguoi_lap=self.admin_user,
                )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PhieuNhap.objects.create(
                    ma_phieu_nhap="PN91",
                    tong_gia_tri=-100,
                    nguoi_lap=self.admin_user,
                )

        receipt = create_import_receipt(user=self.admin_user)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ChiTietPhieuNhap.objects.create(
                    ma_phieu_nhap=receipt,
                    ma_sach=self.book1,
                    so_luong=0,
                    don_gia_nhap=10000,
                    thanh_tien=0,
                    ten_sach_da_ghi_nhan=self.book1.ten_sach,
                )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ChiTietPhieuNhap.objects.create(
                    ma_phieu_nhap=receipt,
                    ma_sach=self.book1,
                    so_luong=1,
                    don_gia_nhap=-1,
                    thanh_tien=0,
                    ten_sach_da_ghi_nhan=self.book1.ten_sach,
                )

        ChiTietPhieuNhap.objects.create(
            ma_phieu_nhap=receipt,
            ma_sach=self.book1,
            so_luong=2,
            don_gia_nhap=10000,
            thanh_tien=20000,
            ten_sach_da_ghi_nhan=self.book1.ten_sach,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ChiTietPhieuNhap.objects.create(
                    ma_phieu_nhap=receipt,
                    ma_sach=self.book1,
                    so_luong=3,
                    don_gia_nhap=15000,
                    thanh_tien=45000,
                    ten_sach_da_ghi_nhan=self.book1.ten_sach,
                )

    def test_code_generation_sequence_and_collision_retry(self):
        self.assertEqual(generate_next_import_code(), "PN01")
        r1 = create_import_receipt(user=self.inv_user)
        self.assertEqual(r1.ma_phieu_nhap, "PN01")

        # Non-numeric suffix ignored.
        PhieuNhap.objects.create(ma_phieu_nhap="PN-LEGACY", nguoi_lap=self.inv_user)
        PhieuNhap.objects.create(ma_phieu_nhap="PN09", nguoi_lap=self.inv_user)
        self.assertEqual(generate_next_import_code(), "PN10")

        PhieuNhap.objects.create(ma_phieu_nhap="PN99", nguoi_lap=self.inv_user)
        self.assertEqual(generate_next_import_code(), "PN100")

        with patch(
            "apps.inventory.import_services.generate_next_import_code",
            side_effect=["PN01", "PN99", "PN100"],
        ):
            retried = create_import_receipt(user=self.inv_user)
        self.assertEqual(retried.ma_phieu_nhap, "PN100")

    def test_creator_display_name_priority(self):
        self.assertEqual(format_user_display_name(self.inv_user), "Nguyễn Văn Thủ Kho")
        self.assertEqual(format_user_display_name(self.admin_user), "Quản Trị")
        self.assertEqual(format_user_display_name(self.plain_inv_user), "imp_plain")


class ImportPermissionsAndNavigationTests(ImportTestBase):
    def setUp(self):
        self.draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 2, 40000)],
        )
        self.urls = [
            reverse("inventory:import_list"),
            reverse("inventory:import_create"),
            reverse("inventory:import_detail", kwargs={"code": self.draft.pk}),
            reverse("inventory:import_update", kwargs={"code": self.draft.pk}),
            reverse("inventory:import_confirm", kwargs={"code": self.draft.pk}),
            reverse("inventory:import_cancel", kwargs={"code": self.draft.pk}),
        ]

    def test_anonymous_redirected_to_login(self):
        login_url = reverse("login")
        for url in self.urls:
            with self.subTest(url=url):
                res = self.client.get(url)
                self.assertRedirects(res, f"{login_url}?next={url}", fetch_redirect_response=False)

    def test_sales_and_no_role_receive_403_and_menu_hidden(self):
        for user in (self.sales_user, self.no_role_user):
            self.client.force_login(user)
            dash = self.client.get(reverse("dashboard"))
            self.assertNotContains(dash, reverse("inventory:import_list"))
            for url in self.urls:
                with self.subTest(user=user.username, url=url, method="GET"):
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, 403)
                    self.assertTemplateUsed(res, "403.html")
                with self.subTest(user=user.username, url=url, method="POST"):
                    res = self.client.post(url, {})
                    self.assertEqual(res.status_code, 403)

    def test_admin_superuser_and_inventory_can_access_all_pages_and_nav(self):
        for user in (self.admin_user, self.superuser, self.inv_user):
            self.client.force_login(user)
            for url in self.urls:
                with self.subTest(user=user.username, url=url):
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, 200)
            list_res = self.client.get(reverse("inventory:import_list"))
            active_slugs = [
                item["slug"]
                for section in list_res.context["nav_sections"]
                for item in section["items"]
                if item["is_active"]
            ]
            self.assertEqual(active_slugs, ["imports"])

        placeholder = self.client.get(reverse("module_placeholder", kwargs={"slug": "imports"}))
        self.assertEqual(placeholder.status_code, 404)

    def test_disallowed_http_methods_return_405(self):
        self.client.force_login(self.admin_user)
        self.assertEqual(self.client.post(reverse("inventory:import_list")).status_code, 405)
        self.assertEqual(
            self.client.post(
                reverse("inventory:import_detail", kwargs={"code": self.draft.pk})
            ).status_code,
            405,
        )
        self.assertEqual(self.client.delete(reverse("inventory:import_create")).status_code, 405)


class ImportListAndFilterTests(ImportTestBase):
    def setUp(self):
        self.client.force_login(self.inv_user)
        self.list_url = reverse("inventory:import_list")

    def test_empty_state_columns_and_no_action_column(self):
        res = self.client.get(self.list_url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, EMPTY_RECEIPTS_MESSAGE)
        self.assertContains(res, "Tạo phiếu nhập")
        for header in ("Mã phiếu", "Nhà cung cấp", "Thời gian lập", "Người lập", "Tổng giá trị", "Trạng thái"):
            self.assertContains(res, f">{header}</th>")
        self.assertNotContains(res, "Thao tác")
        # Both date filters open the calendar picker and keep the dd/mm/yyyy format.
        self.assertContains(res, 'data-date-picker="dmy"', count=2)
        self.assertContains(res, 'placeholder="dd/mm/yyyy"', count=2)

    def test_list_displays_values_local_time_vnd_and_supplier_snapshot(self):
        r_no_sup = create_import_receipt(user=self.plain_inv_user)
        r_confirmed = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 3, 50000)],
        )
        _confirm_receipt(r_confirmed, self.inv_user)
        NhaCungCap.objects.filter(pk=self.supplier_active.pk).update(
            ten_nha_cung_cap="Tên NCC Đã Đổi"
        )
        target_local = datetime(2026, 12, 10, 8, 45, tzinfo=LOCAL_TZ)
        PhieuNhap.objects.filter(pk=r_confirmed.pk).update(ngay_tao=target_local)
        PhieuNhap.objects.filter(pk=r_no_sup.pk).update(
            ngay_tao=target_local - timedelta(hours=2)
        )

        res = self.client.get(self.list_url)
        self.assertEqual([row["code"] for row in res.context["rows"]], [r_confirmed.pk, r_no_sup.pk])
        self.assertContains(res, reverse("inventory:import_detail", kwargs={"code": r_confirmed.pk}))
        # The whole row opens the receipt detail (code stays a real link too).
        for receipt in (r_confirmed, r_no_sup):
            self.assertContains(
                res,
                'data-row-href="%s"'
                % reverse("inventory:import_detail", kwargs={"code": receipt.pk}),
            )
        self.assertContains(res, "Công ty Fahasa")
        self.assertNotContains(res, "Tên NCC Đã Đổi")
        self.assertContains(res, "10/12/2026 08:45")
        self.assertContains(res, "Nguyễn Văn Thủ Kho")
        self.assertContains(res, "150.000 ₫")
        self.assertContains(res, "Đã xác nhận")
        self.assertContains(
            res,
            '<td role="cell" class="list-table__wrap" data-label="Nhà cung cấp">—</td>',
            html=True,
        )

    def test_book_title_filter_shows_matching_books_with_quantity_and_price(self):
        receipt = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[
                ImportLineInput(self.book1.pk, 12, 55000),
                ImportLineInput(self.book2.pk, 3, 40000),
            ],
        )
        other = create_import_receipt(
            user=self.inv_user,
            lines=[ImportLineInput(self.book2.pk, 7, 41000)],
        )

        res = self.client.get(self.list_url, {"ten_sach": "dac nhan"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Sách khớp (SL × giá nhập)")
        rows = {row["code"]: row for row in res.context["rows"]}
        self.assertEqual(set(rows), {receipt.pk})
        matched = rows[receipt.pk]["matching_lines"]
        # Only the matching book of the receipt is listed, not the other line.
        self.assertEqual([line["book_code"] for line in matched], [self.book1.pk])
        self.assertEqual(matched[0]["book_title"], "Đắc Nhân Tâm")
        self.assertContains(res, "× 12")
        self.assertContains(res, "55.000 ₫")
        self.assertNotContains(res, "40.000 ₫")

        # Without a title filter the extra column is not shown.
        plain = self.client.get(self.list_url)
        self.assertNotContains(plain, "Sách khớp (SL × giá nhập)")
        self.assertIn(other.pk, [row["code"] for row in plain.context["rows"]])

        # Invalid search (bad date) does not show the column either.
        invalid = self.client.get(self.list_url, {"ten_sach": "dac", "tu_ngay": "99/99/2026"})
        self.assertNotContains(invalid, "Sách khớp (SL × giá nhập)")

    def test_filters_inclusive_local_dates_code_status_and_diacritics_book_title(self):
        r_early = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 1, 50000)],
        )
        r_start = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 1, 50000)],
        )
        r_end = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book2.pk, 2, 60000)],
        )
        r_late = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book2.pk, 1, 60000)],
        )
        _confirm_receipt(r_end, self.inv_user)
        cancel_import_receipt(r_early.pk, reason="Sai đơn", user=self.inv_user)

        PhieuNhap.objects.filter(pk=r_early.pk).update(
            ngay_tao=datetime(2026, 12, 4, 23, 59, 59, tzinfo=LOCAL_TZ)
        )
        # 00:30 +07:00 is 17:30 previous UTC day — must still match 05/12/2026 local!
        PhieuNhap.objects.filter(pk=r_start.pk).update(
            ngay_tao=datetime(2026, 12, 5, 0, 30, 0, tzinfo=LOCAL_TZ)
        )
        PhieuNhap.objects.filter(pk=r_end.pk).update(
            ngay_tao=datetime(2026, 12, 6, 23, 59, 59, 999000, tzinfo=LOCAL_TZ)
        )
        PhieuNhap.objects.filter(pk=r_late.pk).update(
            ngay_tao=datetime(2026, 12, 7, 0, 0, 0, tzinfo=LOCAL_TZ)
        )

        # Inclusive local date range.
        res_date = self.client.get(
            self.list_url, {"tu_ngay": "05/12/2026", "den_ngay": "06/12/2026"}
        )
        self.assertEqual(
            [row["code"] for row in res_date.context["rows"]],
            [r_end.pk, r_start.pk],
        )

        # Code case-insensitive contains.
        res_code = self.client.get(self.list_url, {"ma_phieu": r_end.pk.lower()})
        self.assertEqual([row["code"] for row in res_code.context["rows"]], [r_end.pk])

        # Status filter.
        res_status = self.client.get(self.list_url, {"trang_thai": TrangThaiPhieuNhap.DA_HUY})
        self.assertEqual([row["code"] for row in res_status.context["rows"]], [r_early.pk])

        # Multi-select status filter (same widget as book search): any selected status matches,
        # pagination/detail links keep every selected value, invalid values are rejected.
        res_multi = self.client.get(
            self.list_url,
            {"trang_thai": [TrangThaiPhieuNhap.DA_HUY, TrangThaiPhieuNhap.NHAP]},
        )
        multi_codes = [row["code"] for row in res_multi.context["rows"]]
        self.assertIn(r_early.pk, multi_codes)
        self.assertTrue(
            all(
                PhieuNhap.objects.get(pk=code).trang_thai
                in (TrangThaiPhieuNhap.DA_HUY, TrangThaiPhieuNhap.NHAP)
                for code in multi_codes
            )
        )
        self.assertEqual(
            len(multi_codes),
            PhieuNhap.objects.filter(
                trang_thai__in=(TrangThaiPhieuNhap.DA_HUY, TrangThaiPhieuNhap.NHAP)
            ).count(),
        )
        self.assertContains(res_multi, "data-category-multiselect")
        self.assertContains(res_multi, "trang_thai=DA_HUY&amp;trang_thai=NHAP")
        res_bad_status = self.client.get(self.list_url, {"trang_thai": "SAI"})
        self.assertFalse(res_bad_status.context["show_results"])
        self.assertContains(res_bad_status, "Trạng thái phiếu nhập đã chọn không hợp lệ.")

        # Diacritics-insensitive match on snapshot AND updated live book title.
        Sach.objects.filter(pk=self.book2.pk).update(ten_sach="Hành Trình Phương Đông")
        res_snap = self.client.get(self.list_url, {"ten_sach": "nha gia kim"})
        self.assertEqual(
            [row["code"] for row in res_snap.context["rows"]],
            [r_late.pk, r_end.pk],
        )
        res_live = self.client.get(self.list_url, {"ten_sach": "hanh trinh phuong dong"})
        self.assertEqual(
            [row["code"] for row in res_live.context["rows"]],
            [r_late.pk, r_end.pk],
        )
        res_d_stroke = self.client.get(self.list_url, {"ten_sach": "dac nhan tam"})
        self.assertEqual(
            [row["code"] for row in res_d_stroke.context["rows"]],
            [r_start.pk, r_early.pk],
        )

        # No-match valid search.
        res_empty = self.client.get(self.list_url, {"ma_phieu": "PN9999"})
        self.assertTrue(res_empty.context["show_results"])
        self.assertContains(res_empty, NO_MATCH_RECEIPTS_MESSAGE)

    def test_invalid_dates_and_inverted_range_skip_search(self):
        create_import_receipt(user=self.inv_user)
        bad_queries = [
            ({"tu_ngay": "2026-12-01"}, INVALID_DATE_FORMAT_MESSAGE),
            ({"tu_ngay": "1/12/2026"}, INVALID_DATE_FORMAT_MESSAGE),
            ({"den_ngay": "31/02/2026"}, INVALID_DATE_FORMAT_MESSAGE),
            ({"den_ngay": "not-a-date"}, INVALID_DATE_FORMAT_MESSAGE),
            ({"tu_ngay": "10/12/2026", "den_ngay": "05/12/2026"}, INVALID_DATE_RANGE_MESSAGE),
        ]
        for params, expected_msg in bad_queries:
            with self.subTest(params=params):
                with patch("apps.inventory.import_views.query_import_receipts") as mock_query:
                    res = self.client.get(self.list_url, params)
                mock_query.assert_not_called()
                self.assertEqual(res.status_code, 200)
                self.assertFalse(res.context["show_results"])
                self.assertContains(res, expected_msg)
                self.assertNotContains(res, NO_MATCH_RECEIPTS_MESSAGE)

    def test_pagination_20_per_page(self):
        base_time = datetime(2026, 12, 1, 9, 0, tzinfo=LOCAL_TZ)
        receipts = [
            PhieuNhap(
                ma_phieu_nhap=f"PN{i:02d}",
                ngay_tao=base_time + timedelta(minutes=i),
                nguoi_lap=self.inv_user,
            )
            for i in range(1, 24)
        ]
        PhieuNhap.objects.bulk_create(receipts)

        page1 = self.client.get(self.list_url)
        self.assertEqual(len(page1.context["rows"]), 20)
        self.assertEqual(page1.context["rows"][0]["code"], "PN23")
        self.assertContains(page1, 'class="pagination"')

        page2 = self.client.get(self.list_url, {"page": "2"})
        self.assertEqual(len(page2.context["rows"]), 3)
        self.assertEqual(page2.context["rows"][-1]["code"], "PN01")

    def test_extreme_min_and_max_filter_dates_return_200(self):
        receipt = create_import_receipt(user=self.inv_user)
        for params, expected_codes in (
            ({"den_ngay": "31/12/9999"}, [receipt.pk]),
            ({"tu_ngay": "01/01/0001"}, [receipt.pk]),
            ({"tu_ngay": "01/01/0001", "den_ngay": "31/12/9999"}, [receipt.pk]),
            ({"tu_ngay": "31/12/9999", "den_ngay": "31/12/9999"}, []),
        ):
            with self.subTest(params=params):
                res = self.client.get(self.list_url, params)
                self.assertEqual(res.status_code, 200)
                self.assertTrue(res.context["show_results"])
                self.assertEqual([row["code"] for row in res.context["rows"]], expected_codes)

    def test_book_title_search_paginates_in_db_with_constant_query_count(self):
        base_time = datetime(2026, 12, 1, 9, 0, tzinfo=LOCAL_TZ)
        matching_receipts = [
            PhieuNhap(
                ma_phieu_nhap=f"PNM{i:02d}",
                ngay_tao=base_time + timedelta(minutes=i),
                nguoi_lap=self.inv_user,
                ma_nha_cung_cap=self.supplier_active,
                tong_gia_tri=50000,
            )
            for i in range(1, 24)
        ]
        PhieuNhap.objects.bulk_create(matching_receipts)
        ChiTietPhieuNhap.objects.bulk_create(
            [
                ChiTietPhieuNhap(
                    ma_phieu_nhap=r,
                    ma_sach=self.book1,
                    so_luong=1,
                    don_gia_nhap=50000,
                    thanh_tien=50000,
                    ten_sach_da_ghi_nhan=self.book1.ten_sach,
                )
                for r in matching_receipts
            ]
        )

        def _add_non_matching(start: int, count: int) -> None:
            others = [
                PhieuNhap(
                    ma_phieu_nhap=f"PNO{i:03d}",
                    ngay_tao=base_time + timedelta(hours=1, minutes=i),
                    nguoi_lap=self.inv_user,
                    ma_nha_cung_cap=self.supplier_active_2,
                    tong_gia_tri=60000,
                )
                for i in range(start, start + count)
            ]
            PhieuNhap.objects.bulk_create(others)
            ChiTietPhieuNhap.objects.bulk_create(
                [
                    ChiTietPhieuNhap(
                        ma_phieu_nhap=r,
                        ma_sach=self.book2,
                        so_luong=1,
                        don_gia_nhap=60000,
                        thanh_tien=60000,
                        ten_sach_da_ghi_nhan=self.book2.ten_sach,
                    )
                    for r in others
                ]
            )

        _add_non_matching(1, 5)
        with CaptureQueriesContext(connection) as queries_small:
            page1 = self.client.get(self.list_url, {"ten_sach": "dac nhan tam"})
            page2_small = self.client.get(
                self.list_url, {"ten_sach": "dac nhan tam", "page": "2"}
            )
        self.assertEqual(len(page1.context["rows"]), 20)
        self.assertEqual(page1.context["rows"][0]["code"], "PNM23")
        self.assertEqual(
            [row["code"] for row in page2_small.context["rows"]],
            ["PNM03", "PNM02", "PNM01"],
        )

        _add_non_matching(6, 40)
        with CaptureQueriesContext(connection) as queries_large:
            page2_large = self.client.get(
                self.list_url, {"ten_sach": "dac nhan tam", "page": "2"}
            )
        self.assertEqual(
            [row["code"] for row in page2_large.context["rows"]],
            ["PNM03", "PNM02", "PNM01"],
        )
        # Constant query count independent of non-matching receipt volume.
        self.assertEqual(len(queries_large), len(queries_small) // 2)
        # +1 query per page lists the matching books of the displayed receipts.
        self.assertLessEqual(len(queries_large), 8 + 3)


class ImportDetailAndNotFoundTests(ImportTestBase):
    def setUp(self):
        self.client.force_login(self.inv_user)

    def test_detail_actions_per_status(self):
        draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            ghi_chu="Đợt 1",
            lines=[ImportLineInput(self.book1.pk, 4, 30000)],
        )
        draft_res = self.client.get(reverse("inventory:import_detail", kwargs={"code": draft.pk}))
        self.assertContains(draft_res, reverse("inventory:import_update", kwargs={"code": draft.pk}))
        self.assertContains(draft_res, reverse("inventory:import_confirm", kwargs={"code": draft.pk}))
        self.assertContains(draft_res, reverse("inventory:import_cancel", kwargs={"code": draft.pk}))
        self.assertNotContains(draft_res, "Tồn hiện tại")

        _confirm_receipt(draft, self.inv_user)
        with patch.object(
            inventory_services, "lay_so_luong_ton", wraps=inventory_services.lay_so_luong_ton
        ) as mock_stock:
            confirmed_res = self.client.get(
                reverse("inventory:import_detail", kwargs={"code": draft.pk})
            )
        mock_stock.assert_called_once_with(self.book1.pk)
        self.assertContains(confirmed_res, "Tồn hiện tại")
        self.assertContains(confirmed_res, "Thời gian xác nhận")
        self.assertNotContains(
            confirmed_res, reverse("inventory:import_update", kwargs={"code": draft.pk})
        )
        self.assertNotContains(
            confirmed_res, reverse("inventory:import_confirm", kwargs={"code": draft.pk})
        )
        self.assertNotContains(
            confirmed_res, reverse("inventory:import_cancel", kwargs={"code": draft.pk})
        )

        cancelled = create_import_receipt(
            user=self.inv_user,
            lines=[ImportLineInput(self.book2.pk, 2, 20000)],
        )
        cancel_import_receipt(cancelled.pk, reason="Nhập nhầm đầu sách", user=self.admin_user)
        cancel_res = self.client.get(
            reverse("inventory:import_detail", kwargs={"code": cancelled.pk})
        )
        self.assertContains(cancel_res, "Nhập nhầm đầu sách")
        self.assertContains(cancel_res, "Quản Trị")
        self.assertContains(cancel_res, "Thời điểm hủy")
        self.assertContains(cancel_res, self.book2.ma_sach)
        self.assertNotContains(
            cancel_res, reverse("inventory:import_update", kwargs={"code": cancelled.pk})
        )
        self.assertNotContains(
            cancel_res, reverse("inventory:import_confirm", kwargs={"code": cancelled.pk})
        )
        self.assertNotContains(
            cancel_res, reverse("inventory:import_cancel", kwargs={"code": cancelled.pk})
        )

    def test_unknown_code_returns_404_on_all_receipt_urls(self):
        code = "PN-KHONG-TON-TAI"
        urls = [
            reverse("inventory:import_detail", kwargs={"code": code}),
            reverse("inventory:import_update", kwargs={"code": code}),
            reverse("inventory:import_confirm", kwargs={"code": code}),
            reverse("inventory:import_cancel", kwargs={"code": code}),
        ]
        for url in urls:
            with self.subTest(url=url, method="GET"):
                res = self.client.get(url)
                self.assertEqual(res.status_code, 404)
                self.assertTemplateUsed(res, "inventory/imports/not_found.html")
                self.assertContains(res, RECEIPT_NOT_FOUND_MESSAGE, status_code=404)
        for url in urls[1:]:
            with self.subTest(url=url, method="POST"):
                res = self.client.post(url, {})
                self.assertEqual(res.status_code, 404)
        self.assertEqual(PhieuNhap.objects.count(), 0)


class ImportCreateAndEditDraftTests(ImportTestBase):
    def setUp(self):
        self.client.force_login(self.inv_user)
        self.create_url = reverse("inventory:import_create")

    def test_create_form_supplier_and_book_options(self):
        res = self.client.get(self.create_url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, f"{self.supplier_active.pk} – {self.supplier_active.ten_nha_cung_cap}")
        self.assertNotContains(res, self.supplier_inactive.pk)
        self.assertContains(res, f"{self.book1.pk} – {self.book1.ten_sach}")
        self.assertContains(
            res,
            f"{self.discontinued_book.pk} – {self.discontinued_book.ten_sach} (Ngừng kinh doanh)",
        )

    def test_create_draft_empty_and_with_lines_leaves_stock_unchanged(self):
        # Empty draft (no supplier, only blank row ignored).
        res_empty = self.client.post(
            self.create_url,
            _formset_post([("", "", "")]),
        )
        self.assertRedirects(
            res_empty, reverse("inventory:import_detail", kwargs={"code": "PN01"})
        )
        r1 = PhieuNhap.objects.get(pk="PN01")
        self.assertIsNone(r1.ma_nha_cung_cap)
        self.assertEqual(r1.tong_gia_tri, 0)
        self.assertEqual(r1.chi_tiet.count(), 0)
        self.assertEqual(r1.trang_thai, TrangThaiPhieuNhap.NHAP)

        # Draft with normal book, zero-price promotional discontinued book, and an ignored blank row.
        res_full = self.client.post(
            self.create_url,
            _formset_post(
                [
                    (self.book1.pk, "5", "40000"),
                    ("", "", ""),
                    (self.discontinued_book.pk, "2", "0"),
                ],
                ma_nha_cung_cap=self.supplier_active.pk,
                ghi_chu="  Nhập đầu kỳ  ",
            ),
            follow=True,
        )
        self.assertRedirects(
            res_full, reverse("inventory:import_detail", kwargs={"code": "PN02"})
        )
        self.assertContains(res_full, "Đã lưu phiếu nhập nháp PN02.")
        r2 = PhieuNhap.objects.get(pk="PN02")
        self.assertEqual(r2.tong_gia_tri, 200000)
        self.assertEqual(r2.ghi_chu, "Nhập đầu kỳ")
        self.assertEqual(r2.nguoi_lap_id, self.inv_user.pk)
        self.assertEqual(r2.chi_tiet.count(), 2)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.discontinued_book.pk), 0)

        audit = NhatKyThaoTac.objects.get(
            loai_doi_tuong=AUDIT_OBJECT_IMPORT,
            ma_doi_tuong="PN02",
            hanh_dong=AUDIT_ACTION_CREATE,
        )
        self.assertIsNone(audit.du_lieu_truoc)
        after = json.loads(audit.du_lieu_sau)
        self.assertEqual(after["tong_gia_tri"], 200000)
        self.assertEqual(len(after["chi_tiet"]), 2)

    def test_numeric_inputs_have_maxlength_and_huge_total_forms_is_safe(self):
        res = self.client.get(reverse("inventory:import_create"))
        self.assertContains(res, 'maxlength="11"')  # quantity: 10 digits + sign
        self.assertContains(res, 'maxlength="20"')  # price: 19 digits + sign
        data = _formset_post([(self.book1.pk, "2", "10000")])
        data[next(k for k in data if k.endswith("-TOTAL_FORMS"))] = "9" * 5000
        before = PhieuNhap.objects.count()
        res = self.client.post(reverse("inventory:import_create"), data)
        self.assertNotEqual(res.status_code, 500)
        self.assertEqual(PhieuNhap.objects.count(), before)

    def test_create_validation_rules(self):
        cases = [
            (
                "discontinued supplier",
                _formset_post([], ma_nha_cung_cap=self.supplier_inactive.pk),
                SUPPLIER_INACTIVE_ERROR_MESSAGE,
            ),
            (
                "unknown supplier",
                _formset_post([], ma_nha_cung_cap="NCC999"),
                SUPPLIER_NOT_FOUND_ERROR_MESSAGE,
            ),
            (
                # Longer than Python's int() digit limit: must be a form error, not HTTP 500.
                "huge qty string",
                _formset_post([(self.book1.pk, "9" * 5000, "10000")]),
                "Số lượng không được vượt quá 2.147.483.647.",
            ),
            (
                "huge price string",
                _formset_post([(self.book1.pk, "2", "9" * 5000)]),
                "Đơn giá nhập vượt quá giới hạn cho phép.",
            ),
            (
                "zero qty",
                _formset_post([(self.book1.pk, "0", "10000")]),
                "Số lượng phải lớn hơn 0.",
            ),
            (
                "negative qty",
                _formset_post([(self.book1.pk, "-2", "10000")]),
                "Số lượng phải lớn hơn 0.",
            ),
            (
                "decimal qty",
                _formset_post([(self.book1.pk, "1.5", "10000")]),
                "Số lượng phải là số nguyên dương.",
            ),
            (
                "non-numeric qty",
                _formset_post([(self.book1.pk, "abc", "10000")]),
                "Số lượng phải là số nguyên dương.",
            ),
            (
                "negative price",
                _formset_post([(self.book1.pk, "2", "-1")]),
                "Đơn giá nhập không được âm.",
            ),
            (
                "decimal price",
                _formset_post([(self.book1.pk, "2", "12.5")]),
                "Đơn giá nhập phải là số nguyên không âm (VNĐ).",
            ),
            (
                "comma price",
                _formset_post([(self.book1.pk, "2", "10,000")]),
                "Đơn giá nhập phải là số nguyên không âm (VNĐ).",
            ),
            (
                "partial row missing price",
                _formset_post([(self.book1.pk, "2", "")]),
                "Vui lòng nhập đơn giá nhập.",
            ),
            (
                "partial row missing qty",
                _formset_post([(self.book1.pk, "", "50000")]),
                "Vui lòng nhập số lượng.",
            ),
            (
                "partial row missing book",
                _formset_post([("", "2", "50000")]),
                "Vui lòng chọn sách.",
            ),
            (
                "unknown book",
                _formset_post([("S999999", "2", "50000")]),
                BOOK_NOT_FOUND_ERROR_MESSAGE,
            ),
            (
                "duplicate book",
                _formset_post(
                    [(self.book1.pk, "2", "50000"), (self.book1.pk, "3", "45000")]
                ),
                DUPLICATE_BOOK_ERROR_MESSAGE,
            ),
            (
                "missing management form",
                {"ma_nha_cung_cap": "", "ghi_chu": ""},
                "Dữ liệu danh sách sách không hợp lệ.",
            ),
        ]
        for label, payload, expected_error in cases:
            with self.subTest(label=label):
                res = self.client.post(self.create_url, payload)
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, expected_error)
        self.assertEqual(PhieuNhap.objects.count(), 0)

    def test_import_form_error_summary_links_header_and_line_controls_with_single_alert(self):
        payload = _formset_post(
            [("", "0", "-5000")],
            ma_nha_cung_cap=self.supplier_inactive.pk,
            ghi_chu="Giữ ghi chú phiếu nhập",
        )
        res = self.client.post(self.create_url, payload)
        self.assertEqual(res.status_code, 200)
        html = res.content.decode("utf-8")

        self.assertIn("Vui lòng kiểm tra 4 mục bên dưới", html)
        self.assertIn("data-error-summary-autofocus", html)
        self.assertIn('role="group"', html)
        self.assertIn('aria-labelledby="import-error-summary-title"', html)
        self.assertIn('tabindex="-1"', html)
        # Links exist, carry live-sync metadata, and match actual rendered visible control IDs.
        for target_id in (
            "id_ma_nha_cung_cap",
            "id_lines-0-ma_sach",
            "id_lines-0-so_luong",
            "id_lines-0-don_gia_nhap",
        ):
            self.assertIn(f'href="#{target_id}"', html)
            self.assertIn(f'data-error-target="{target_id}"', html)
            self.assertIn(f'id="{target_id}"', html)
        self.assertIn('data-error-base-label="Số lượng"', html)
        self.assertIn('data-error-summary-title', html)
        # At most one role="alert" region and entered value preserved.
        self.assertLessEqual(html.count('role="alert"'), 1)
        self.assertIn("Giữ ghi chú phiếu nhập", html)

        # Non-form / lines errors appear in the same top error summary.
        bad_mgmt = self.client.post(self.create_url, {"ma_nha_cung_cap": "", "ghi_chu": ""})
        bad_html = bad_mgmt.content.decode("utf-8")
        self.assertIn("data-error-summary", bad_html)
        self.assertIn("Dữ liệu danh sách sách không hợp lệ.", bad_html)
        self.assertLessEqual(bad_html.count('role="alert"'), 1)

        # Confirmation form (cancel receipt) already has a warning alert: failed submit yields at most one.
        draft = create_import_receipt(user=self.inv_user)
        cancel_url = reverse("inventory:import_cancel", kwargs={"code": draft.pk})
        cancel_res = self.client.post(cancel_url, {"ly_do_huy": ""})
        self.assertEqual(cancel_res.status_code, 200)
        cancel_html = cancel_res.content.decode("utf-8")
        self.assertIn("Vui lòng kiểm tra 1 mục bên dưới", cancel_html)
        self.assertIn('href="#id_ly_do_huy"', cancel_html)
        self.assertIn('role="group"', cancel_html)
        self.assertIn("data-error-summary-autofocus", cancel_html)
        self.assertLessEqual(cancel_html.count('role="alert"'), 1)

    def test_service_rejects_bool_float_and_discontinued_supplier(self):
        with self.assertRaises(ImportLinesValidationError):
            create_import_receipt(user=self.inv_user, lines=[ImportLineInput(self.book1.pk, True, 1000)])
        with self.assertRaises(ImportLinesValidationError):
            create_import_receipt(user=self.inv_user, lines=[ImportLineInput(self.book1.pk, 2, 10.5)])
        with self.assertRaises(ImportSupplierError):
            create_import_receipt(user=self.inv_user, ma_nha_cung_cap=self.supplier_inactive.pk)

    def test_edit_draft_keeps_discontinued_supplier_but_rejects_switching_to_another_discontinued(self):
        draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 2, 30000)],
        )
        NhaCungCap.objects.filter(pk=self.supplier_active.pk).update(
            trang_thai_hop_tac=TrangThaiHopTac.NGUNG_HOP_TAC
        )
        edit_url = reverse("inventory:import_update", kwargs={"code": draft.pk})
        get_res = self.client.get(edit_url)
        self.assertEqual(get_res.status_code, 200)
        self.assertContains(get_res, f"{self.supplier_active.ten_nha_cung_cap} (Ngừng hợp tác)")
        token = get_res.context["form"]["version_token"].value()

        # Switching to another discontinued supplier is blocked.
        bad_res = self.client.post(
            edit_url,
            _formset_post(
                [(self.book1.pk, "2", "30000")],
                ma_nha_cung_cap=self.supplier_inactive_2.pk,
                version_token=token,
            ),
        )
        self.assertEqual(bad_res.status_code, 200)
        self.assertContains(bad_res, SUPPLIER_INACTIVE_ERROR_MESSAGE)

        # Keeping the existing discontinued supplier succeeds and preserves unchanged line.
        Sach.objects.filter(pk=self.book1.pk).update(ten_sach="Đắc Nhân Tâm (Bản Mới)")
        original_created_at = draft.ngay_tao
        ok_res = self.client.post(
            edit_url,
            _formset_post(
                [(self.book1.pk, "2", "30000")],
                ma_nha_cung_cap=self.supplier_active.pk,
                ghi_chu="Cập nhật ghi chú",
                version_token=token,
                extra={
                    "ma_phieu_nhap": "HACK99",
                    "ngay_tao": "2020-01-01T00:00:00Z",
                    "nguoi_lap": str(self.admin_user.pk),
                },
            ),
        )
        self.assertRedirects(ok_res, reverse("inventory:import_detail", kwargs={"code": draft.pk}))
        draft.refresh_from_db()
        self.assertEqual(draft.ma_nha_cung_cap_id, self.supplier_active.pk)
        self.assertEqual(draft.ghi_chu, "Cập nhật ghi chú")
        self.assertEqual(draft.ngay_tao, original_created_at)
        self.assertEqual(draft.nguoi_lap_id, self.inv_user.pk)
        self.assertEqual(draft.tong_gia_tri, 60000)
        line = draft.chi_tiet.get()
        self.assertEqual(line.ten_sach_da_ghi_nhan, "Đắc Nhân Tâm (Bản Mới)")
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)

        audit = NhatKyThaoTac.objects.get(
            loai_doi_tuong=AUDIT_OBJECT_IMPORT,
            ma_doi_tuong=draft.pk,
            hanh_dong=AUDIT_ACTION_UPDATE,
        )
        self.assertEqual(json.loads(audit.du_lieu_truoc)["ghi_chu"], None)
        self.assertEqual(json.loads(audit.du_lieu_sau)["ghi_chu"], "Cập nhật ghi chú")
        self.assertEqual(len(json.loads(audit.du_lieu_sau)["chi_tiet"]), 1)

    def test_edit_stale_form_refused_including_aba_change_and_orm_change(self):
        draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            ghi_chu="Ban đầu",
            lines=[ImportLineInput(self.book1.pk, 2, 30000)],
        )
        edit_url = reverse("inventory:import_update", kwargs={"code": draft.pk})
        stale_token = self.client.get(edit_url).context["form"]["version_token"].value()

        # User B edits draft to "Tạm" then back to "Ban đầu" (ABA).
        token_b1 = compute_receipt_version_token(draft)
        update_import_receipt(
            draft.pk,
            user=self.admin_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            ghi_chu="Tạm",
            lines=[ImportLineInput(self.book1.pk, 2, 30000)],
            expected_token=token_b1,
        )
        draft.refresh_from_db()
        token_b2 = compute_receipt_version_token(draft)
        update_import_receipt(
            draft.pk,
            user=self.admin_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            ghi_chu="Ban đầu",
            lines=[ImportLineInput(self.book1.pk, 2, 30000)],
            expected_token=token_b2,
        )

        # User A submits with stale token -> refused, must reopen.
        res = self.client.post(
            edit_url,
            _formset_post(
                [(self.book2.pk, "9", "99000")],
                ma_nha_cung_cap=self.supplier_active_2.pk,
                ghi_chu="Ghi đè cũ",
                version_token=stale_token,
            ),
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, RECEIPT_STALE_MESSAGE)
        self.assertContains(res, "Mở lại biểu mẫu")
        draft.refresh_from_db()
        self.assertEqual(draft.ghi_chu, "Ban đầu")
        self.assertEqual(draft.ma_nha_cung_cap_id, self.supplier_active.pk)
        self.assertEqual(list(draft.chi_tiet.values_list("ma_sach_id", flat=True)), [self.book1.pk])

        # Direct ORM mutation without bumping phien_ban is also rejected.
        fresh_token = compute_receipt_version_token(draft)
        ChiTietPhieuNhap.objects.filter(ma_phieu_nhap=draft).update(so_luong=7)
        with self.assertRaises(ImportReceiptStaleError):
            update_import_receipt(
                draft.pk,
                user=self.inv_user,
                ma_nha_cung_cap=self.supplier_active.pk,
                ghi_chu="Cố lưu",
                lines=[ImportLineInput(self.book1.pk, 1, 10000)],
                expected_token=fresh_token,
            )

    def test_max_import_lines_enforced_without_http_400(self):
        get_res = self.client.get(self.create_url)
        self.assertContains(get_res, f'data-max-lines="{MAX_IMPORT_LINES}"')
        self.assertContains(get_res, "data-import-max-lines-notice")

        extra_books = [
            Sach(
                ma_sach=f"SB{i:04d}",
                isbn=f"9786049{i:06d}",
                ten_sach=f"Sách giới hạn {i}",
                nam_xuat_ban=2025,
                gia_ban_hien_hanh=50000,
                nha_xuat_ban=self.publisher,
            )
            for i in range(1, MAX_IMPORT_LINES + 2)
        ]
        Sach.objects.bulk_create(extra_books)

        over_rows = [(book.ma_sach, "1", "10000") for book in extra_books]
        over_payload = _formset_post(over_rows, ma_nha_cung_cap=self.supplier_active.pk)
        # Reserve headroom for csrfmiddlewaretoken and version_token under default limit.
        self.assertLessEqual(len(over_payload) + 2, settings.DATA_UPLOAD_MAX_NUMBER_FIELDS)

        over_res = self.client.post(self.create_url, over_payload)
        self.assertEqual(over_res.status_code, 200)
        self.assertContains(over_res, MAX_IMPORT_LINES_ERROR_MESSAGE)
        self.assertContains(over_res, "data-add-import-line disabled")
        self.assertEqual(PhieuNhap.objects.count(), 0)

        with self.assertRaises(ImportLinesValidationError):
            create_import_receipt(
                user=self.inv_user,
                lines=[ImportLineInput(book.ma_sach, 1, 10000) for book in extra_books],
            )

        exact_rows = over_rows[:MAX_IMPORT_LINES]
        exact_payload = _formset_post(exact_rows, ma_nha_cung_cap=self.supplier_active.pk)
        exact_res = self.client.post(self.create_url, exact_payload)
        self.assertRedirects(
            exact_res, reverse("inventory:import_detail", kwargs={"code": "PN01"})
        )
        receipt = PhieuNhap.objects.get(pk="PN01")
        self.assertEqual(receipt.chi_tiet.count(), MAX_IMPORT_LINES)
        self.assertEqual(receipt.tong_gia_tri, MAX_IMPORT_LINES * 10000)

    def test_removed_row_does_not_reappear_after_validation_error(self):
        # Renumbered submission (row 2 removed by JS, TOTAL_FORMS updated to 2).
        renumbered_payload = _formset_post(
            [
                (self.book1.pk, "0", "40000"),
                (self.discontinued_book.pk, "3", "20000"),
            ]
        )
        res_renumbered = self.client.post(self.create_url, renumbered_payload)
        self.assertEqual(res_renumbered.status_code, 200)
        forms_renumbered = res_renumbered.context["line_formset"].forms
        self.assertEqual(len(forms_renumbered), 2)
        self.assertEqual(
            [f["ma_sach"].value() for f in forms_renumbered],
            [self.book1.pk, self.discontinued_book.pk],
        )

        # Sparse submission (middle row index 1 keys removed while TOTAL_FORMS stayed 3).
        sparse_payload = {
            "ma_nha_cung_cap": self.supplier_active.pk,
            "ghi_chu": "",
            "lines-TOTAL_FORMS": "3",
            "lines-INITIAL_FORMS": "0",
            "lines-MIN_NUM_FORMS": "0",
            "lines-MAX_NUM_FORMS": str(MAX_IMPORT_LINES),
            "lines-0-ma_sach": self.book1.pk,
            "lines-0-so_luong": "0",
            "lines-0-don_gia_nhap": "40000",
            "lines-2-ma_sach": self.discontinued_book.pk,
            "lines-2-so_luong": "3",
            "lines-2-don_gia_nhap": "20000",
        }
        res_sparse = self.client.post(self.create_url, sparse_payload)
        self.assertEqual(res_sparse.status_code, 200)
        forms_sparse = res_sparse.context["line_formset"].forms
        self.assertEqual(len(forms_sparse), 2)
        self.assertEqual(
            [f["ma_sach"].value() for f in forms_sparse],
            [self.book1.pk, self.discontinued_book.pk],
        )
        self.assertContains(res_sparse, 'name="lines-TOTAL_FORMS" value="2"')

        # Same guarantee on draft edit when removing row 2 while row 1 fails validation.
        draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[
                ImportLineInput(self.book1.pk, 1, 40000),
                ImportLineInput(self.book2.pk, 2, 30000),
                ImportLineInput(self.discontinued_book.pk, 3, 20000),
            ],
        )
        edit_url = reverse("inventory:import_update", kwargs={"code": draft.pk})
        token = self.client.get(edit_url).context["form"]["version_token"].value()
        sparse_edit_payload = {**sparse_payload, "version_token": token}
        res_edit = self.client.post(edit_url, sparse_edit_payload)
        self.assertEqual(res_edit.status_code, 200)
        edit_forms = res_edit.context["line_formset"].forms
        self.assertEqual(len(edit_forms), 2)
        self.assertEqual(
            [f["ma_sach"].value() for f in edit_forms],
            [self.book1.pk, self.discontinued_book.pk],
        )


class ImportConfirmAndCancelTests(ImportTestBase):
    def setUp(self):
        self.client.force_login(self.inv_user)

    def test_confirm_page_has_single_submit_button_and_confirm_adds_stock_once(self):
        draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[
                ImportLineInput(self.book1.pk, 10, 45000),
                ImportLineInput(self.discontinued_book.pk, 3, 20000),
            ],
        )
        # Tamper stored totals and rename book/supplier before confirm to verify recompute & snapshot.
        ChiTietPhieuNhap.objects.filter(ma_phieu_nhap=draft, ma_sach=self.book1).update(thanh_tien=1)
        PhieuNhap.objects.filter(pk=draft.pk).update(tong_gia_tri=1)
        Sach.objects.filter(pk=self.book1.pk).update(ten_sach="Đắc Nhân Tâm Trước Chốt")

        confirm_url = reverse("inventory:import_confirm", kwargs={"code": draft.pk})
        detail_url = reverse("inventory:import_detail", kwargs={"code": draft.pk})
        get_res = self.client.get(confirm_url)
        self.assertEqual(get_res.status_code, 200)
        html = get_res.content.decode("utf-8")
        main_html = html.split("<main", 1)[1].split("</main>", 1)[0]
        self.assertEqual(main_html.count('type="submit"'), 1)
        self.assertContains(get_res, "data-single-submit-button", count=1)
        self.assertContains(get_res, 'data-loading-label="Đang xử lý..."')
        self.assertContains(get_res, "510.000 ₫")
        confirm_token = get_res.context["confirm_token"]
        self.assertTrue(confirm_token)

        post_res = self.client.post(confirm_url, {"confirm_token": confirm_token}, follow=True)
        self.assertRedirects(post_res, detail_url)
        self.assertContains(post_res, "Đã xác nhận")
        self.assertContains(post_res, "Tồn hiện tại")

        draft.refresh_from_db()
        self.assertEqual(draft.trang_thai, TrangThaiPhieuNhap.DA_XAC_NHAN)
        self.assertTrue(draft.da_ap_dung_ton_kho)
        self.assertIsNotNone(draft.ngay_xac_nhan)
        self.assertEqual(draft.tong_gia_tri, 510000)
        self.assertEqual(draft.ten_nha_cung_cap_da_ghi_nhan, "Công ty Fahasa")
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 10)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.discontinued_book.pk), 3)

        # Renaming supplier and book AFTER confirmation does not affect frozen snapshots.
        NhaCungCap.objects.filter(pk=self.supplier_active.pk).update(ten_nha_cung_cap="Fahasa Mới")
        Sach.objects.filter(pk=self.book1.pk).update(ten_sach="Đắc Nhân Tâm Sau Chốt")
        after_detail = self.client.get(detail_url)
        self.assertContains(after_detail, "Công ty Fahasa")
        self.assertNotContains(after_detail, "Fahasa Mới")
        self.assertContains(after_detail, "Đắc Nhân Tâm Trước Chốt")
        self.assertNotContains(after_detail, "Đắc Nhân Tâm Sau Chốt")

        # Audit log recorded for confirmation.
        audit = NhatKyThaoTac.objects.get(
            loai_doi_tuong=AUDIT_OBJECT_IMPORT,
            ma_doi_tuong=draft.pk,
            hanh_dong=AUDIT_ACTION_CONFIRM,
        )
        self.assertEqual(json.loads(audit.du_lieu_truoc)["trang_thai"], TrangThaiPhieuNhap.NHAP)
        self.assertTrue(json.loads(audit.du_lieu_sau)["da_ap_dung_ton_kho"])

        # Repeated confirm via HTTP and direct service does NOT add stock again.
        repeat_res = self.client.post(confirm_url, {"confirm_token": confirm_token}, follow=True)
        self.assertRedirects(repeat_res, detail_url)
        self.assertContains(repeat_res, ALREADY_CONFIRMED_MESSAGE)
        with self.assertRaises(ImportReceiptAlreadyConfirmedError):
            confirm_import_receipt(draft.pk, user=self.inv_user, expected_token=confirm_token)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 10)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.discontinued_book.pk), 3)

    def test_confirm_refuses_stale_draft_after_review_and_fresh_confirm_succeeds(self):
        draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 10, 40000)],
        )
        confirm_url = reverse("inventory:import_confirm", kwargs={"code": draft.pk})
        detail_url = reverse("inventory:import_detail", kwargs={"code": draft.pk})
        old_token = self.client.get(confirm_url).context["confirm_token"]

        # Another user edits quantity from 10 to 100 after the confirm page was opened.
        update_import_receipt(
            draft.pk,
            user=self.admin_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 100, 40000)],
            expected_token=compute_receipt_version_token(draft),
        )

        # Submitting the old confirmation is refused and sends user back to a fresh confirm page.
        stale_res = self.client.post(confirm_url, {"confirm_token": old_token}, follow=True)
        self.assertRedirects(stale_res, confirm_url)
        self.assertContains(stale_res, "chưa hoàn tất")
        self.assertContains(stale_res, CONFIRM_STALE_REASON_MESSAGE)
        draft.refresh_from_db()
        self.assertEqual(draft.trang_thai, TrangThaiPhieuNhap.NHAP)
        self.assertFalse(draft.da_ap_dung_ton_kho)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)

        # Missing token is also rejected at the service boundary.
        with self.assertRaises(ImportReceiptConfirmStaleError) as ctx:
            confirm_import_receipt(draft.pk, user=self.inv_user, expected_token="")
        self.assertIn("chưa hoàn tất", str(ctx.exception))

        # Renaming the supplier after opening the confirm page forces re-review too.
        renamed_check_token = stale_res.context["confirm_token"]
        NhaCungCap.objects.filter(pk=self.supplier_active.pk).update(
            ten_nha_cung_cap="Công ty Fahasa Đổi Tên"
        )
        rename_res = self.client.post(
            confirm_url, {"confirm_token": renamed_check_token}, follow=True
        )
        self.assertRedirects(rename_res, confirm_url)
        self.assertContains(rename_res, "chưa hoàn tất")
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)

        # Confirming from the fresh page applies the reviewed quantity (100).
        fresh_token = rename_res.context["confirm_token"]
        ok_res = self.client.post(confirm_url, {"confirm_token": fresh_token}, follow=True)
        self.assertRedirects(ok_res, detail_url)
        draft.refresh_from_db()
        self.assertEqual(draft.trang_thai, TrangThaiPhieuNhap.DA_XAC_NHAN)
        self.assertEqual(draft.ten_nha_cung_cap_da_ghi_nhan, "Công ty Fahasa Đổi Tên")
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 100)

    def test_confirm_refuses_already_applied_flag_missing_supplier_inactive_supplier_and_empty_lines(self):
        flagged = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 5, 10000)],
        )
        PhieuNhap.objects.filter(pk=flagged.pk).update(da_ap_dung_ton_kho=True)
        with self.assertRaises(ImportReceiptAlreadyConfirmedError):
            _confirm_receipt(flagged, self.inv_user)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)

        no_supplier = create_import_receipt(
            user=self.inv_user,
            lines=[ImportLineInput(self.book1.pk, 5, 10000)],
        )
        no_sup_url = reverse("inventory:import_confirm", kwargs={"code": no_supplier.pk})
        no_sup_token = self.client.get(no_sup_url).context["confirm_token"]
        res_no_sup = self.client.post(no_sup_url, {"confirm_token": no_sup_token})
        self.assertEqual(res_no_sup.status_code, 200)
        self.assertContains(res_no_sup, "chưa hoàn tất")
        self.assertContains(res_no_sup, CONFIRM_SUPPLIER_REQUIRED_MESSAGE)
        no_supplier.refresh_from_db()
        self.assertEqual(no_supplier.trang_thai, TrangThaiPhieuNhap.NHAP)

        empty_lines = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
        )
        empty_url = reverse("inventory:import_confirm", kwargs={"code": empty_lines.pk})
        empty_token = self.client.get(empty_url).context["confirm_token"]
        res_empty = self.client.post(empty_url, {"confirm_token": empty_token})
        self.assertEqual(res_empty.status_code, 200)
        self.assertContains(res_empty, "chưa hoàn tất")
        self.assertContains(res_empty, CONFIRM_LINES_REQUIRED_MESSAGE)
        empty_lines.refresh_from_db()
        self.assertEqual(empty_lines.trang_thai, TrangThaiPhieuNhap.NHAP)

        with_discontinued = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 5, 10000)],
        )
        inact_url = reverse("inventory:import_confirm", kwargs={"code": with_discontinued.pk})
        # Capture confirm token while supplier is still active, then discontinue it before POST.
        inact_token = self.client.get(inact_url).context["confirm_token"]
        NhaCungCap.objects.filter(pk=self.supplier_active.pk).update(
            trang_thai_hop_tac=TrangThaiHopTac.NGUNG_HOP_TAC
        )
        res_inact = self.client.post(inact_url, {"confirm_token": inact_token})
        self.assertEqual(res_inact.status_code, 200)
        self.assertContains(res_inact, "chưa hoàn tất")
        self.assertContains(res_inact, CONFIRM_SUPPLIER_INACTIVE_MESSAGE, count=1)
        with self.assertRaises(ImportReceiptConfirmValidationError) as ctx:
            _confirm_receipt(with_discontinued, self.inv_user)
        self.assertIn("chưa hoàn tất", str(ctx.exception))
        self.assertIn(CONFIRM_SUPPLIER_INACTIVE_MESSAGE, str(ctx.exception))
        with_discontinued.refresh_from_db()
        self.assertEqual(with_discontinued.trang_thai, TrangThaiPhieuNhap.NHAP)
        self.assertFalse(with_discontinued.da_ap_dung_ton_kho)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)

        # Invalid line magnitude refused with incomplete notice at service level.
        NhaCungCap.objects.filter(pk=self.supplier_active.pk).update(
            trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC
        )
        overflow_draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 2, 10000)],
        )
        ChiTietPhieuNhap.objects.filter(ma_phieu_nhap=overflow_draft).update(
            don_gia_nhap=9_223_372_036_854_775_800
        )
        with self.assertRaises(ImportReceiptConfirmValidationError) as overflow_ctx:
            _confirm_receipt(overflow_draft, self.inv_user)
        self.assertIn("chưa hoàn tất", str(overflow_ctx.exception))

    def test_confirm_rolls_back_on_error_inside_and_after_ap_dung_phieu_nhap(self):
        draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[
                ImportLineInput(self.book1.pk, 4, 25000),
                ImportLineInput(self.book2.pk, 6, 30000),
            ],
        )
        confirm_url = reverse("inventory:import_confirm", kwargs={"code": draft.pk})
        detail_url = reverse("inventory:import_detail", kwargs={"code": draft.pk})

        # Failure inside ap_dung_phieu_nhap (after modifying stock for one book).
        def fail_midway(phieu, dong):
            inventory_services.cong_ton_kho([(self.book1.pk, 4)])
            raise inventory_services.TonKhoError("Lỗi mô phỏng giữa chừng.")

        confirm_token = self.client.get(confirm_url).context["confirm_token"]
        with (
            self.assertLogs("apps.inventory.import_views", level="ERROR"),
            patch("apps.inventory.services.ap_dung_phieu_nhap", side_effect=fail_midway),
        ):
            res = self.client.post(confirm_url, {"confirm_token": confirm_token}, follow=True)
        self.assertRedirects(res, detail_url)
        self.assertContains(res, "chưa hoàn tất")
        draft.refresh_from_db()
        self.assertEqual(draft.trang_thai, TrangThaiPhieuNhap.NHAP)
        self.assertFalse(draft.da_ap_dung_ton_kho)
        self.assertIsNone(draft.ngay_xac_nhan)
        self.assertIsNone(draft.ten_nha_cung_cap_da_ghi_nhan)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book2.pk), 0)

        # Failure AFTER ap_dung_phieu_nhap succeeds (e.g. during record_audit_log).
        with patch(
            "apps.inventory.import_services.record_audit_log",
            side_effect=DatabaseError("audit write failure"),
        ):
            with self.assertRaises(ImportReceiptConfirmFailedError) as ctx:
                _confirm_receipt(draft, self.inv_user)
        self.assertIn("chưa hoàn tất", str(ctx.exception))
        draft.refresh_from_db()
        self.assertEqual(draft.trang_thai, TrangThaiPhieuNhap.NHAP)
        self.assertFalse(draft.da_ap_dung_ton_kho)
        self.assertIsNone(draft.ngay_xac_nhan)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book2.pk), 0)

    def test_cancel_draft_and_non_draft_refusals(self):
        draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 3, 20000)],
        )
        cancel_url = reverse("inventory:import_cancel", kwargs={"code": draft.pk})
        edit_url = reverse("inventory:import_update", kwargs={"code": draft.pk})
        confirm_url = reverse("inventory:import_confirm", kwargs={"code": draft.pk})
        detail_url = reverse("inventory:import_detail", kwargs={"code": draft.pk})
        draft_token = compute_receipt_version_token(draft)

        # Blank reason rejected.
        blank_res = self.client.post(cancel_url, {"ly_do_huy": "   "})
        self.assertEqual(blank_res.status_code, 200)
        self.assertContains(blank_res, "Vui lòng nhập lý do hủy phiếu.")
        draft.refresh_from_db()
        self.assertEqual(draft.trang_thai, TrangThaiPhieuNhap.NHAP)

        # Too-long reason rejected.
        long_res = self.client.post(cancel_url, {"ly_do_huy": "x" * 256})
        self.assertEqual(long_res.status_code, 200)
        self.assertContains(long_res, "không được vượt quá 255 ký tự")

        # Valid cancel preserves lines and leaves stock unchanged.
        ok_res = self.client.post(cancel_url, {"ly_do_huy": "  Nhà cung cấp báo hết hàng  "}, follow=True)
        self.assertRedirects(ok_res, detail_url)
        draft.refresh_from_db()
        self.assertEqual(draft.trang_thai, TrangThaiPhieuNhap.DA_HUY)
        self.assertEqual(draft.ly_do_huy, "Nhà cung cấp báo hết hàng")
        self.assertEqual(draft.nguoi_huy_id, self.inv_user.pk)
        self.assertIsNotNone(draft.thoi_diem_huy)
        self.assertEqual(draft.chi_tiet.count(), 1)
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)

        audit = NhatKyThaoTac.objects.get(
            loai_doi_tuong=AUDIT_OBJECT_IMPORT,
            ma_doi_tuong=draft.pk,
            hanh_dong=AUDIT_ACTION_CANCEL,
        )
        self.assertEqual(audit.ly_do, "Nhà cung cấp báo hết hàng")

        # Cancelled receipt is permanently read-only (AF-08 / BF-05).
        self.assertContains(self.client.post(edit_url, {}, follow=True), NOT_DRAFT_EDIT_MESSAGE)
        cancelled_confirm_res = self.client.post(confirm_url, {}, follow=True)
        self.assertContains(cancelled_confirm_res, "chưa hoàn tất")
        self.assertContains(cancelled_confirm_res, CANCELLED_CONFIRM_MESSAGE)
        self.assertContains(
            self.client.post(cancel_url, {"ly_do_huy": "Lý do khác"}, follow=True),
            ALREADY_CANCELLED_MESSAGE,
        )
        with self.assertRaises(ImportReceiptNotDraftError):
            update_import_receipt(draft.pk, user=self.inv_user, expected_token=draft_token)
        with self.assertRaises(ImportReceiptNotDraftError) as cancel_confirm_ctx:
            _confirm_receipt(draft, self.inv_user)
        self.assertIn("chưa hoàn tất", str(cancel_confirm_ctx.exception))
        with self.assertRaises(ImportReceiptAlreadyCancelledError):
            cancel_import_receipt(draft.pk, reason="Lý do khác", user=self.inv_user)
        draft.refresh_from_db()
        self.assertEqual(draft.ly_do_huy, "Nhà cung cấp báo hết hàng")

        # Confirmed receipt refuses edit and cancel with AF-06 message.
        confirmed = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book2.pk, 2, 35000)],
        )
        confirmed_token = compute_receipt_version_token(confirmed)
        _confirm_receipt(confirmed, self.inv_user)
        c_edit = reverse("inventory:import_update", kwargs={"code": confirmed.pk})
        c_cancel = reverse("inventory:import_cancel", kwargs={"code": confirmed.pk})
        self.assertContains(self.client.get(c_edit, follow=True), CONFIRMED_IMMUTABLE_MESSAGE)
        self.assertContains(self.client.post(c_edit, {}, follow=True), CONFIRMED_IMMUTABLE_MESSAGE)
        self.assertContains(self.client.get(c_cancel, follow=True), CONFIRMED_IMMUTABLE_MESSAGE)
        self.assertContains(
            self.client.post(c_cancel, {"ly_do_huy": "Hủy"}, follow=True),
            CONFIRMED_IMMUTABLE_MESSAGE,
        )
        with self.assertRaises(ImportReceiptConfirmedError):
            update_import_receipt(confirmed.pk, user=self.inv_user, expected_token=confirmed_token)
        with self.assertRaises(ImportReceiptConfirmedError):
            cancel_import_receipt(confirmed.pk, reason="Hủy", user=self.inv_user)


class ImportAdminAndCrossModuleFkTests(ImportTestBase):
    def test_admin_models_are_strictly_view_only_for_superuser(self):
        receipt = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 1, 20000)],
        )
        line = receipt.chi_tiet.get()
        request = RequestFactory().get("/admin/")
        request.user = self.superuser

        for model, obj in ((PhieuNhap, receipt), (ChiTietPhieuNhap, line)):
            with self.subTest(model=model.__name__):
                self.assertIn(model, admin.site._registry)
                model_admin = admin.site._registry[model]
                self.assertIsNone(model_admin.actions)
                self.assertEqual(model_admin.get_actions(request), {})
                self.assertFalse(model_admin.has_add_permission(request))
                self.assertFalse(model_admin.has_change_permission(request))
                self.assertFalse(model_admin.has_change_permission(request, obj))
                self.assertFalse(model_admin.has_delete_permission(request))
                self.assertFalse(model_admin.has_delete_permission(request, obj))

        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(reverse("admin:inventory_phieunhap_changelist")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:inventory_phieunhap_add")).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("admin:inventory_phieunhap_delete", args=[receipt.pk])).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("admin:inventory_chitietphieunhap_add")).status_code,
            403,
        )

    def test_cn09_supplier_tax_code_locked_and_delete_blocked_by_real_receipt_fk(self):
        create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
        )
        self.assertTrue(has_business_references(self.supplier_active))

        identity_token = compute_supplier_identity_token(self.supplier_active.pk)
        with self.assertRaises(TaxCodeLockedError):
            update_supplier(
                self.supplier_active.pk,
                ten_nha_cung_cap=self.supplier_active.ten_nha_cung_cap,
                so_dien_thoai=self.supplier_active.so_dien_thoai,
                dia_chi=self.supplier_active.dia_chi,
                ma_so_thue="0307777777",
                expected_token=identity_token,
            )

        delete_token = compute_supplier_delete_token(self.supplier_active)
        with self.assertRaises(SupplierDeleteBlockedError):
            delete_supplier(
                self.supplier_active.pk,
                user=self.admin_user,
                expected_token=delete_token,
            )

        with self.assertRaises(ProtectedError):
            self.supplier_active.delete()

        # Unreferenced supplier remains unaffected.
        self.assertFalse(has_business_references(self.supplier_active_2))

    def test_cn07_book_delete_blocked_by_real_receipt_line_fk(self):
        create_import_receipt(
            user=self.inv_user,
            lines=[ImportLineInput(self.book1.pk, 2, 30000)],
        )
        self.assertEqual(inventory_services.lay_so_luong_ton(self.book1.pk), 0)
        token = compute_book_delete_token(self.book1)
        with self.assertRaises(BookDeleteBlockedError):
            delete_book(self.book1, user=self.admin_user, expected_token=token)
        with self.assertRaises(ProtectedError):
            self.book1.delete()


class SeedImportsCommandTests(TestCase):
    def _seed_prerequisites(self) -> None:
        call_command("seed_data", stdout=StringIO())
        with override_settings(DEBUG=True):
            call_command("seed_demo_users", stdout=StringIO())
        call_command("seed_suppliers", stdout=StringIO())

    def test_seed_imports_creates_20_receipts_updates_stock_and_is_idempotent(self):
        self._seed_prerequisites()

        out = StringIO()
        call_command("seed_imports", stdout=out)
        self.assertIn(
            "Đã tạo 20 phiếu nhập mẫu (14 đã xác nhận, 4 nháp, 2 đã hủy).",
            out.getvalue(),
        )

        receipts = list(
            PhieuNhap.objects.select_related("ma_nha_cung_cap", "nguoi_lap", "nguoi_huy")
            .prefetch_related("chi_tiet__ma_sach")
            .order_by("ngay_tao", "ma_phieu_nhap")
        )
        self.assertEqual(len(receipts), 20)

        confirmed = [r for r in receipts if r.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN]
        drafts = [r for r in receipts if r.trang_thai == TrangThaiPhieuNhap.NHAP]
        cancelled = [r for r in receipts if r.trang_thai == TrangThaiPhieuNhap.DA_HUY]
        self.assertEqual(len(confirmed), 14)
        self.assertEqual(len(drafts), 4)
        self.assertEqual(len(cancelled), 2)

        # Draft mix includes at least one without a supplier and one without lines.
        self.assertTrue(any(r.ma_nha_cung_cap_id is None for r in drafts))
        self.assertTrue(any(r.chi_tiet.count() == 0 for r in drafts))

        # Cancelled receipts have Vietnamese reason, canceller, and timestamp after creation.
        for r in cancelled:
            self.assertTrue((r.ly_do_huy or "").strip())
            self.assertIsNotNone(r.nguoi_huy_id)
            self.assertIsNotNone(r.thoi_diem_huy)
            self.assertGreater(r.thoi_diem_huy, r.ngay_tao)

        # Creators alternate between inventory_demo and admin_demo.
        creator_names = [r.nguoi_lap.username for r in receipts]
        expected_creators = [
            "inventory_demo" if i % 2 == 0 else "admin_demo" for i in range(20)
        ]
        self.assertEqual(creator_names, expected_creators)

        now = timezone.now()
        ninety_days_ago = now - timedelta(days=90)
        expected_stock: dict[str, int] = defaultdict(int)
        has_discontinued_line = False
        draft_or_cancel_only_books: set[str] = set()

        for r in receipts:
            self.assertGreaterEqual(r.ngay_tao, ninety_days_ago)
            self.assertLessEqual(r.ngay_tao, now)
            lines = list(r.chi_tiet.all())
            book_ids = [line.ma_sach_id for line in lines]
            self.assertEqual(len(book_ids), len(set(book_ids)))
            if lines:
                self.assertLessEqual(len(lines), 6)
            line_sum = 0
            for line in lines:
                self.assertGreaterEqual(line.so_luong, 5)
                self.assertLessEqual(line.so_luong, 100)
                self.assertGreaterEqual(line.don_gia_nhap, 0)
                self.assertEqual(line.thanh_tien, line.so_luong * line.don_gia_nhap)
                self.assertEqual(line.ten_sach_da_ghi_nhan, line.ma_sach.ten_sach)
                line_sum += line.thanh_tien
                if (
                    line.ma_sach.trang_thai_kinh_doanh
                    == TrangThaiKinhDoanh.NGUNG_KINH_DOANH
                ):
                    has_discontinued_line = True
                if r.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN:
                    expected_stock[line.ma_sach_id] += line.so_luong
                else:
                    draft_or_cancel_only_books.add(line.ma_sach_id)
            self.assertEqual(r.tong_gia_tri, line_sum)

        self.assertTrue(has_discontinued_line)
        for r in confirmed:
            self.assertIsNotNone(r.ma_nha_cung_cap)
            self.assertEqual(
                r.ma_nha_cung_cap.trang_thai_hop_tac,
                TrangThaiHopTac.DANG_HOP_TAC,
            )
            self.assertEqual(
                r.ten_nha_cung_cap_da_ghi_nhan,
                r.ma_nha_cung_cap.ten_nha_cung_cap,
            )
            self.assertTrue(r.da_ap_dung_ton_kho)
            self.assertGreater(r.chi_tiet.count(), 0)
            self.assertGreater(r.ngay_xac_nhan, r.ngay_tao)

        # Stock of every seeded book matches exactly the sum of its confirmed lines.
        stock_snapshot_after_first: dict[str, int] = {}
        for ma_sach in Sach.objects.values_list("ma_sach", flat=True):
            actual = inventory_services.lay_so_luong_ton(ma_sach)
            self.assertEqual(actual, expected_stock.get(ma_sach, 0))
            stock_snapshot_after_first[ma_sach] = actual
        for ma_sach in draft_or_cancel_only_books - set(expected_stock):
            self.assertEqual(stock_snapshot_after_first[ma_sach], 0)

        self.assertEqual(
            NhatKyThaoTac.objects.filter(
                loai_doi_tuong=AUDIT_OBJECT_IMPORT, hanh_dong=AUDIT_ACTION_CREATE
            ).count(),
            20,
        )
        self.assertEqual(
            NhatKyThaoTac.objects.filter(
                loai_doi_tuong=AUDIT_OBJECT_IMPORT, hanh_dong=AUDIT_ACTION_CONFIRM
            ).count(),
            14,
        )
        self.assertEqual(
            NhatKyThaoTac.objects.filter(
                loai_doi_tuong=AUDIT_OBJECT_IMPORT, hanh_dong=AUDIT_ACTION_CANCEL
            ).count(),
            2,
        )

        # Re-running creates nothing and leaves stock and audit logs untouched.
        out_second = StringIO()
        call_command("seed_imports", stdout=out_second)
        self.assertIn("đã tồn tại", out_second.getvalue())
        self.assertEqual(PhieuNhap.objects.count(), 20)
        for ma_sach, expected_qty in stock_snapshot_after_first.items():
            self.assertEqual(inventory_services.lay_so_luong_ton(ma_sach), expected_qty)

    def test_seed_imports_appends_after_existing_receipt_codes(self):
        self._seed_prerequisites()
        admin_demo = User.objects.get(username="admin_demo")
        existing = create_import_receipt(user=admin_demo, ghi_chu="Phiếu thực tế sẵn có")
        self.assertEqual(existing.ma_phieu_nhap, "PN01")

        call_command("seed_imports", stdout=StringIO())
        self.assertEqual(PhieuNhap.objects.count(), 21)
        self.assertTrue(PhieuNhap.objects.filter(pk="PN02").exists())
        self.assertTrue(PhieuNhap.objects.filter(pk="PN21").exists())

    def test_seed_imports_missing_prerequisites_raises_command_error_without_writes(self):
        # 1. Missing demo users.
        call_command("seed_data", stdout=StringIO())
        call_command("seed_suppliers", stdout=StringIO())
        with self.assertRaises(CommandError) as ctx_users:
            call_command("seed_imports", stdout=StringIO())
        self.assertIn("seed_demo_users", str(ctx_users.exception))
        self.assertEqual(PhieuNhap.objects.count(), 0)
        self.assertEqual(ChiTietPhieuNhap.objects.count(), 0)
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

        # 2. Missing active suppliers (only discontinued exists).
        with override_settings(DEBUG=True):
            call_command("seed_demo_users", stdout=StringIO())
        NhaCungCap.objects.update(trang_thai_hop_tac=TrangThaiHopTac.NGUNG_HOP_TAC)
        with self.assertRaises(CommandError) as ctx_suppliers:
            call_command("seed_imports", stdout=StringIO())
        self.assertIn("seed_suppliers", str(ctx_suppliers.exception))
        self.assertEqual(PhieuNhap.objects.count(), 0)

        # 3. Missing books (even when non-demo staff books exist).
        NhaCungCap.objects.update(trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC)
        inventory_services.TonKho.objects.all().delete()
        Sach.objects.all().delete()
        real_pub = NhaXuatBan.objects.get(pk="NXB01")
        Sach.objects.bulk_create(
            [
                Sach(
                    ma_sach=f"REAL{i:02d}",
                    isbn=f"97860480000{i:02d}",
                    ten_sach=f"Sách thực tế {i}",
                    nam_xuat_ban=2025,
                    gia_ban_hien_hanh=90000,
                    nha_xuat_ban=real_pub,
                )
                for i in range(1, 8)
            ]
        )
        with self.assertRaises(CommandError) as ctx_books:
            call_command("seed_imports", stdout=StringIO())
        self.assertIn("seed_data", str(ctx_books.exception))
        self.assertEqual(PhieuNhap.objects.count(), 0)

    def test_seed_imports_backdates_audit_timestamps_and_snapshots(self):
        self._seed_prerequisites()
        call_command("seed_imports", stdout=StringIO())

        for receipt in PhieuNhap.objects.all():
            created_iso = receipt.ngay_tao.isoformat()
            create_log = NhatKyThaoTac.objects.get(
                loai_doi_tuong=AUDIT_OBJECT_IMPORT,
                ma_doi_tuong=receipt.pk,
                hanh_dong=AUDIT_ACTION_CREATE,
            )
            self.assertEqual(create_log.thoi_diem, receipt.ngay_tao)
            self.assertIsNone(create_log.du_lieu_truoc)
            self.assertEqual(json.loads(create_log.du_lieu_sau)["ngay_tao"], created_iso)

            if receipt.trang_thai == TrangThaiPhieuNhap.DA_XAC_NHAN:
                confirm_log = NhatKyThaoTac.objects.get(
                    loai_doi_tuong=AUDIT_OBJECT_IMPORT,
                    ma_doi_tuong=receipt.pk,
                    hanh_dong=AUDIT_ACTION_CONFIRM,
                )
                before = json.loads(confirm_log.du_lieu_truoc)
                after = json.loads(confirm_log.du_lieu_sau)
                self.assertEqual(confirm_log.thoi_diem, receipt.ngay_xac_nhan)
                self.assertEqual(before["ngay_tao"], created_iso)
                self.assertIsNone(before["ngay_xac_nhan"])
                self.assertEqual(after["ngay_tao"], created_iso)
                self.assertEqual(after["ngay_xac_nhan"], receipt.ngay_xac_nhan.isoformat())
            elif receipt.trang_thai == TrangThaiPhieuNhap.DA_HUY:
                cancel_log = NhatKyThaoTac.objects.get(
                    loai_doi_tuong=AUDIT_OBJECT_IMPORT,
                    ma_doi_tuong=receipt.pk,
                    hanh_dong=AUDIT_ACTION_CANCEL,
                )
                before = json.loads(cancel_log.du_lieu_truoc)
                after = json.loads(cancel_log.du_lieu_sau)
                self.assertEqual(cancel_log.thoi_diem, receipt.thoi_diem_huy)
                self.assertEqual(before["ngay_tao"], created_iso)
                self.assertIsNone(before["thoi_diem_huy"])
                self.assertEqual(after["ngay_tao"], created_iso)
                self.assertEqual(after["thoi_diem_huy"], receipt.thoi_diem_huy.isoformat())

    def test_seed_imports_ignores_non_demo_books_and_suppliers(self):
        self._seed_prerequisites()
        real_pub = NhaXuatBan.objects.get(pk="NXB01")
        real_book = Sach.objects.create(
            ma_sach="S999999",
            isbn="9786047999999",
            ten_sach="Sách thật của cửa hàng",
            nam_xuat_ban=2025,
            gia_ban_hien_hanh=120000,
            nha_xuat_ban=real_pub,
        )
        # Replace one demo code with a staff book carrying a different ISBN.
        inventory_services.TonKho.objects.filter(sach_id="S000001").delete()
        Sach.objects.filter(pk="S000001").delete()
        colliding_real_book = Sach.objects.create(
            ma_sach="S000001",
            isbn="9786047888888",
            ten_sach="Sách thật trùng mã S000001",
            nam_xuat_ban=2025,
            gia_ban_hien_hanh=110000,
            nha_xuat_ban=real_pub,
        )
        real_supplier = NhaCungCap.objects.create(
            ma_nha_cung_cap="NCC99",
            ten_nha_cung_cap="Nhà cung cấp thật",
            so_dien_thoai="0988888888",
            dia_chi="1 Đồng Khởi, Q1",
            ma_so_thue="0399999999",
            trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC,
        )
        # Only non-demo active suppliers -> refused without writes.
        NhaCungCap.objects.exclude(pk=real_supplier.pk).update(
            trang_thai_hop_tac=TrangThaiHopTac.NGUNG_HOP_TAC
        )
        with self.assertRaises(CommandError) as ctx_sup:
            call_command("seed_imports", stdout=StringIO())
        self.assertIn("seed_suppliers", str(ctx_sup.exception))
        self.assertEqual(PhieuNhap.objects.count(), 0)

        # Restore demo suppliers and seed -> non-demo book and supplier untouched.
        NhaCungCap.objects.exclude(pk=real_supplier.pk).update(
            trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC
        )
        call_command("seed_imports", stdout=StringIO())
        self.assertEqual(PhieuNhap.objects.count(), 20)
        self.assertFalse(
            ChiTietPhieuNhap.objects.filter(
                ma_sach__in=[real_book, colliding_real_book]
            ).exists()
        )
        self.assertEqual(inventory_services.lay_so_luong_ton(real_book.pk), 0)
        self.assertEqual(inventory_services.lay_so_luong_ton(colliding_real_book.pk), 0)
        self.assertFalse(PhieuNhap.objects.filter(ma_nha_cung_cap=real_supplier).exists())
        self.assertFalse(has_business_references(real_supplier))


class ImportUiRedesignTests(ImportTestBase):
    def setUp(self):
        self.client.force_login(self.inv_user)
        self.draft = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 5, 50000)],
        )
        self.confirmed = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book1.pk, 3, 60000)],
        )
        confirm_import_receipt(
            self.confirmed.pk,
            user=self.inv_user,
            expected_token=compute_receipt_confirm_token(self.confirmed),
        )
        self.cancelled = create_import_receipt(
            user=self.inv_user,
            ma_nha_cung_cap=self.supplier_active.pk,
            lines=[ImportLineInput(self.book2.pk, 2, 40000)],
        )
        cancel_import_receipt(
            self.cancelled.pk,
            user=self.inv_user,
            reason="Hủy phiếu kiểm thử UI",
        )

    def test_status_badge_map_and_dot_badges_across_import_pages(self):
        from apps.inventory.import_services import STATUS_BADGE_CLASSES, get_status_badge_class

        self.assertEqual(STATUS_BADGE_CLASSES[TrangThaiPhieuNhap.NHAP], "badge--warning")
        self.assertEqual(STATUS_BADGE_CLASSES[TrangThaiPhieuNhap.DA_XAC_NHAN], "badge--success")
        self.assertEqual(STATUS_BADGE_CLASSES[TrangThaiPhieuNhap.DA_HUY], "badge--neutral")
        self.assertEqual(get_status_badge_class("UNKNOWN"), "badge--neutral")

        list_html = self.client.get(reverse("inventory:import_list")).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--warning">Nháp</span>', list_html)
        self.assertIn('<span class="badge badge--dot badge--success">Đã xác nhận</span>', list_html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Đã hủy</span>', list_html)
        self.assertNotIn("badge--danger", list_html)

        # Detail pages keep non-dot "n dòng" badge and dot status badges, including discontinued supplier.
        NhaCungCap.objects.filter(pk=self.supplier_active.pk).update(
            trang_thai_hop_tac=TrangThaiHopTac.NGUNG_HOP_TAC
        )

        draft_detail = self.client.get(
            reverse("inventory:import_detail", kwargs={"code": self.draft.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--warning">Nháp</span>', draft_detail)
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng hợp tác</span>', draft_detail)
        self.assertIn('<span class="badge badge--muted">1 dòng</span>', draft_detail)
        self.assertIn("list-table--cards", draft_detail)
        self.assertIn('role="table"', draft_detail)
        self.assertIn('data-label="Thành tiền"', draft_detail)

        cancelled_detail = self.client.get(
            reverse("inventory:import_detail", kwargs={"code": self.cancelled.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--neutral">Đã hủy</span>', cancelled_detail)
        self.assertNotIn("badge--danger", cancelled_detail)

        confirm_html = self.client.get(
            reverse("inventory:import_confirm", kwargs={"code": self.draft.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--warning">Nháp</span>', confirm_html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng hợp tác</span>', confirm_html)
        self.assertIn("list-table--cards", confirm_html)

        cancel_html = self.client.get(
            reverse("inventory:import_cancel", kwargs={"code": self.draft.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--warning">Nháp</span>', cancel_html)

    def test_import_filters_clear_button_row_click_and_danger_buttons(self):
        solid_danger_re = re.compile(r'class="[^"]*\bbtn--danger\b(?!-outline)')
        list_url = reverse("inventory:import_list")

        res = self.client.get(list_url)
        html = res.content.decode("utf-8")
        self.assertIn("list-filter-bar", html)
        self.assertIn("list-table--cards", html)
        self.assertIn('class="list-table__wrap" data-label="Nhà cung cấp"', html)
        self.assertIn('class="list-table__wrap" data-label="Người lập"', html)
        self.assertNotIn('list-table__stack" data-label="Nhà cung cấp"', html)
        self.assertNotIn('list-table__stack" data-label="Người lập"', html)
        matched_html = self.client.get(list_url, {"ten_sach": self.book1.ten_sach}).content.decode("utf-8")
        self.assertIn('class="list-table__wrap list-table__stack" data-label="Sách khớp"', matched_html)
        self.assertIn(f'data-row-href="{reverse("inventory:import_detail", kwargs={"code": self.draft.pk})}"', html)
        self.assertNotIn("Xóa điều kiện", html)
        self.assertNotIn("Xóa bộ lọc", html)
        self.assertIsNone(solid_danger_re.search(html))

        empty_res = self.client.get(list_url, {"tu_ngay": "", "den_ngay": "", "ma_phieu": "  ", "ten_sach": ""})
        self.assertNotContains(empty_res, "Xóa bộ lọc")

        filtered_res = self.client.get(list_url, {"ma_phieu": self.draft.pk})
        self.assertContains(filtered_res, "Xóa bộ lọc")

        invalid_res = self.client.get(list_url, {"tu_ngay": "99/99/9999"})
        self.assertContains(invalid_res, "Xóa bộ lọc")

        # Detail uses outlined cancel button; form uses outlined remove-line buttons (and keeps scrollable table).
        detail_html = self.client.get(
            reverse("inventory:import_detail", kwargs={"code": self.draft.pk})
        ).content.decode("utf-8")
        self.assertIn("btn--danger-outline", detail_html)
        self.assertIsNone(solid_danger_re.search(detail_html))

        for form_url in (
            reverse("inventory:import_create"),
            reverse("inventory:import_update", kwargs={"code": self.draft.pk}),
        ):
            form_html = self.client.get(form_url).content.decode("utf-8")
            self.assertIn("btn--danger-outline", form_html)
            self.assertIsNone(solid_danger_re.search(form_html))
            self.assertIn("import-lines-table", form_html)
            self.assertNotIn("list-table--cards", form_html)

        # Final cancel confirm keeps solid red submit button.
        cancel_html = self.client.get(
            reverse("inventory:import_cancel", kwargs={"code": self.draft.pk})
        ).content.decode("utf-8")
        self.assertIsNotNone(solid_danger_re.search(cancel_html))
