"""Tests for CN09 – Quản lý nhà cung cấp."""

from contextlib import contextmanager
from io import StringIO
import json
import re
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.accounts.roles import ADMIN, INVENTORY, SALES
from apps.common.models import NhatKyThaoTac
from apps.inventory import supplier_services
from apps.inventory.models import NhaCungCap, TrangThaiHopTac

User = get_user_model()


def _create_user(username: str, roles=(), **extra):
    user = User.objects.create_user(username=username, password="Password@123", **extra)
    for role in roles:
        user.groups.add(Group.objects.get(name=role))
    return user


def _make_supplier(
    code: str = "NCC01",
    name: str = "Công ty Sách Minh Khai",
    phone: str = "0901234567",
    address: str = "249 Nguyễn Thị Minh Khai, Quận 1, TP.HCM",
    email: str | None = "info@minhkhai.example.vn",
    tax_code: str | None = "0301111111",
    status: str = TrangThaiHopTac.DANG_HOP_TAC,
) -> NhaCungCap:
    return NhaCungCap.objects.create(
        ma_nha_cung_cap=code,
        ten_nha_cung_cap=name,
        so_dien_thoai=phone,
        dia_chi=address,
        email=email,
        ma_so_thue=tax_code,
        trang_thai_hop_tac=status,
    )


def _extract_hidden_input(response, field_name: str) -> str:
    html = response.content.decode("utf-8")
    pattern = re.compile(
        rf'<input\b[^>]*name="{re.escape(field_name)}"[^>]*>',
        re.IGNORECASE,
    )
    match = pattern.search(html)
    if match is None:
        raise AssertionError(f"Hidden input {field_name!r} not found in response HTML.")
    value_match = re.search(r'value="([^"]*)"', match.group(0))
    return value_match.group(1) if value_match else ""


def _build_fake_relation(
    *,
    field_name: str = "ma_nha_cung_cap",
    counts_by_code: dict[str, int] | None = None,
    many_to_many: bool = False,
    through=None,
    verbose_name_plural: str = "Phiếu nhập",
    recorded_calls: list[dict] | None = None,
):
    """Build a ``ManyToOneRel``/``ManyToManyRel`` stand-in for testing.

    CN10 (``PhieuNhap``) does not exist yet in this branch, so tests patch
    ``NhaCungCap._meta.__dict__['related_objects']`` with this stub instead of
    registering a fake Django model globally.
    """
    mapping = counts_by_code or {}

    class _FakeQuerySet:
        def __init__(self, count_value: int):
            self._count = count_value

        def count(self) -> int:
            return self._count

    class _FakeManager:
        def filter(self, **kwargs):
            if recorded_calls is not None:
                recorded_calls.append(kwargs)
            target = kwargs.get(field_name)
            code = target.pk if isinstance(target, NhaCungCap) else target
            return _FakeQuerySet(mapping.get(code, 0))

    fake_model = type(
        f"FakeRelated_{verbose_name_plural}",
        (),
        {
            "_base_manager": _FakeManager(),
            "_meta": SimpleNamespace(
                verbose_name_plural=verbose_name_plural,
                db_table="phieu_nhap",
            ),
        },
    )
    return SimpleNamespace(
        name=f"fake_{field_name}_set",
        many_to_many=many_to_many,
        related_model=fake_model,
        field=SimpleNamespace(name=field_name),
        through=through,
        is_cached=lambda _instance: False,
    )


@contextmanager
def _patch_related_objects(relations: tuple):
    # Ensure cached_property is populated before patching instance __dict__.
    _ = NhaCungCap._meta.related_objects
    with patch.dict(NhaCungCap._meta.__dict__, {"related_objects": relations}):
        yield


class SupplierModelAndAdminTests(TestCase):
    def test_table_defaults_and_null_tax_codes(self):
        self.assertEqual(NhaCungCap._meta.db_table, "nha_cung_cap")
        first = NhaCungCap.objects.create(
            ma_nha_cung_cap="NCC01",
            ten_nha_cung_cap="NCC A",
            so_dien_thoai="0901234567",
            dia_chi="Hà Nội",
        )
        second = NhaCungCap.objects.create(
            ma_nha_cung_cap="NCC02",
            ten_nha_cung_cap="NCC B",
            so_dien_thoai="0901234567",
            dia_chi="Hà Nội",
        )
        self.assertEqual(first.trang_thai_hop_tac, TrangThaiHopTac.DANG_HOP_TAC)
        self.assertIsNone(first.email)
        self.assertIsNone(first.ma_so_thue)
        self.assertIsNone(second.ma_so_thue)
        self.assertEqual(str(first), "NCC01 - NCC A")

    def test_duplicate_non_null_tax_code_rejected_by_db(self):
        _make_supplier(code="NCC01", tax_code="0101234567")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                _make_supplier(code="NCC02", tax_code="0101234567")

    def test_empty_string_tax_code_and_invalid_status_rejected_by_db(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                _make_supplier(code="NCC01", tax_code="")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                _make_supplier(code="NCC02", tax_code=None, status="INVALID")

    def test_admin_registration_is_strictly_view_only_for_superuser(self):
        self.assertIn(NhaCungCap, admin.site._registry)
        model_admin = admin.site._registry[NhaCungCap]
        superuser = User.objects.create_superuser(
            username="admin_view_only_super",
            email="admin_super@example.com",
            password="Password@123",
        )
        supplier = _make_supplier(code="NCC01", tax_code="0301111111")
        request = RequestFactory().get("/admin/")
        request.user = superuser

        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_change_permission(request, obj=supplier))
        self.assertFalse(model_admin.has_delete_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request, obj=supplier))
        self.assertEqual(model_admin.get_actions(request), {})

        self.client.force_login(superuser)
        changelist_url = reverse("admin:inventory_nhacungcap_changelist")
        change_url = reverse("admin:inventory_nhacungcap_change", args=[supplier.pk])
        add_url = reverse("admin:inventory_nhacungcap_add")
        delete_url = reverse("admin:inventory_nhacungcap_delete", args=[supplier.pk])

        changelist_res = self.client.get(changelist_url)
        self.assertEqual(changelist_res.status_code, 200)
        self.assertNotContains(changelist_res, "delete_selected")
        self.assertEqual(self.client.get(change_url).status_code, 200)

        add_res = self.client.post(
            add_url,
            {
                "ma_nha_cung_cap": "NCC02",
                "ten_nha_cung_cap": "Bypass Admin",
                "so_dien_thoai": "invalid",
                "dia_chi": "Hà Nội",
            },
        )
        self.assertEqual(add_res.status_code, 403)
        self.assertFalse(NhaCungCap.objects.filter(pk="NCC02").exists())

        change_post_res = self.client.post(
            change_url,
            {
                "ten_nha_cung_cap": "Đổi qua admin",
                "so_dien_thoai": "0901234567",
                "dia_chi": "Hà Nội",
            },
        )
        self.assertEqual(change_post_res.status_code, 403)
        supplier.refresh_from_db()
        self.assertEqual(supplier.ten_nha_cung_cap, "Công ty Sách Minh Khai")

        delete_res = self.client.post(delete_url, {"post": "yes"})
        self.assertEqual(delete_res.status_code, 403)
        # With actions disabled, Django ignores delete_selected POSTs on the changelist.
        for extra in ({}, {"post": "yes"}):
            bulk_delete_res = self.client.post(
                changelist_url,
                {"action": "delete_selected", "_selected_action": [supplier.pk], **extra},
            )
            self.assertEqual(bulk_delete_res.status_code, 200)
        self.assertTrue(NhaCungCap.objects.filter(pk="NCC01").exists())


class SupplierServiceTests(TestCase):
    def test_generate_next_supplier_code_widths_and_filtering(self):
        self.assertEqual(supplier_services.generate_next_supplier_code(), "NCC01")

        _make_supplier(code="NCC01", tax_code=None)
        _make_supplier(code="NCC02", tax_code=None)
        self.assertEqual(supplier_services.generate_next_supplier_code(), "NCC03")

        # Non-matching codes (including hyphen, letters, foreign prefix, Arabic-Indic digits) are ignored.
        for ignored in ("NCC-999", "NCCABC", "NCC05A", "OTHER500", "NCC٩٩٩"):
            _make_supplier(code=ignored, tax_code=None)
        self.assertEqual(supplier_services.generate_next_supplier_code(), "NCC03")

        _make_supplier(code="NCC0009", tax_code=None)
        self.assertEqual(supplier_services.generate_next_supplier_code(), "NCC0010")

    def test_generate_next_supplier_code_rollover_from_99_to_100(self):
        _make_supplier(code="NCC99", tax_code=None)
        self.assertEqual(supplier_services.generate_next_supplier_code(), "NCC100")

    def test_create_supplier_retries_on_code_collision(self):
        original_save = NhaCungCap.save
        calls = {"count": 0}

        def flaky_save(instance, *args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise IntegrityError(
                    "UNIQUE constraint failed: nha_cung_cap.ma_nha_cung_cap"
                )
            return original_save(instance, *args, **kwargs)

        with patch.object(NhaCungCap, "save", autospec=True, side_effect=flaky_save):
            with patch.object(
                supplier_services,
                "generate_next_supplier_code",
                side_effect=["NCC01", "NCC02"],
            ):
                created = supplier_services.create_supplier(
                    ten_nha_cung_cap="NCC Mới",
                    so_dien_thoai="0912 345 678",
                    dia_chi="Hà Nội",
                )
        self.assertEqual(created.ma_nha_cung_cap, "NCC02")
        self.assertEqual(calls["count"], 2)

    def test_active_supplier_helpers_for_cn10(self):
        s2 = _make_supplier(code="NCC02", tax_code=None)
        s1 = _make_supplier(code="NCC01", tax_code=None)
        s3 = _make_supplier(
            code="NCC03",
            tax_code=None,
            status=TrangThaiHopTac.NGUNG_HOP_TAC,
        )
        self.assertEqual(
            list(supplier_services.get_active_suppliers().values_list("pk", flat=True)),
            ["NCC01", "NCC02"],
        )
        self.assertTrue(supplier_services.is_supplier_active(s1))
        self.assertTrue(supplier_services.is_supplier_active(s2))
        self.assertFalse(supplier_services.is_supplier_active(s3))

    def test_generic_reference_detection_and_m2m_through_dedup(self):
        s1 = _make_supplier(code="NCC01", tax_code=None)
        s2 = _make_supplier(code="NCC02", tax_code=None)
        calls: list[dict] = []
        direct_rel = _build_fake_relation(
            field_name="ma_nha_cung_cap",
            counts_by_code={"NCC01": 3, "NCC02": 0},
            recorded_calls=calls,
        )
        duplicate_m2m = _build_fake_relation(
            field_name="nha_cung_cap",
            counts_by_code={"NCC01": 3},
            many_to_many=True,
            through=direct_rel.related_model,
        )
        with _patch_related_objects((direct_rel, duplicate_m2m)):
            blockers_s1 = supplier_services.get_supplier_reference_blockers(s1)
            self.assertEqual(blockers_s1, ("3 Phiếu nhập",))
            self.assertTrue(supplier_services.has_business_references(s1))
            self.assertFalse(supplier_services.has_business_references(s2))
        self.assertEqual(calls[0], {"ma_nha_cung_cap": s1})


class SupplierViewTestMixin:
    @classmethod
    def setUpTestData(cls):
        cls.admin = _create_user(
            "sup_admin",
            roles=(ADMIN,),
            first_name="Quản trị",
            last_name="An",
        )
        cls.superuser = User.objects.create_superuser(
            username="sup_super",
            email="super@example.com",
            password="Password@123",
        )
        cls.inventory = _create_user("sup_inv", roles=(INVENTORY,))
        cls.sales = _create_user("sup_sales", roles=(SALES,))
        cls.no_role = _create_user("sup_none")

    def valid_payload(self, **overrides) -> dict[str, str]:
        data = {
            "ten_nha_cung_cap": "Công ty Sách Nhã Nam",
            "so_dien_thoai": "0912 345 678",
            "dia_chi": "59 Đỗ Quang, Cầu Giấy, Hà Nội",
            "email": "info@nhanam.example.vn",
            "ma_so_thue": "0101641781",
        }
        data.update(overrides)
        return data

    def get_token(self, url: str, field_name: str = "supplier_token") -> str:
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return _extract_hidden_input(response, field_name)


class SupplierPermissionTests(SupplierViewTestMixin, TestCase):
    def setUp(self):
        self.supplier = _make_supplier(code="NCC01")
        self.discontinued = _make_supplier(
            code="NCC02",
            tax_code="0302222222",
            status=TrangThaiHopTac.NGUNG_HOP_TAC,
        )
        self.read_urls = [
            reverse("inventory:supplier_list"),
            reverse("inventory:supplier_detail", kwargs={"code": "NCC01"}),
        ]
        self.write_urls = [
            reverse("inventory:supplier_create"),
            reverse("inventory:supplier_update", kwargs={"code": "NCC01"}),
            reverse("inventory:supplier_discontinue", kwargs={"code": "NCC01"}),
            reverse("inventory:supplier_reactivate", kwargs={"code": "NCC02"}),
            reverse("inventory:supplier_delete", kwargs={"code": "NCC01"}),
            reverse("inventory:supplier_update", kwargs={"code": "UNKNOWN"}),
        ]

    def test_anonymous_redirected_to_login_for_all_views(self):
        login_url = reverse("login")
        for url in self.read_urls + self.write_urls:
            for method in ("get", "post"):
                with self.subTest(method=method, url=url):
                    res = getattr(self.client, method)(url)
                    self.assertEqual(res.status_code, 302)
                    self.assertTrue(res["Location"].startswith(f"{login_url}?next="))

    def test_sales_and_no_role_forbidden_everywhere(self):
        for user in (self.sales, self.no_role):
            self.client.force_login(user)
            for url in self.read_urls + self.write_urls:
                for method in ("get", "post"):
                    with self.subTest(user=user.username, method=method, url=url):
                        res = getattr(self.client, method)(url)
                        self.assertEqual(res.status_code, 403)

    def test_inventory_is_view_only(self):
        self.client.force_login(self.inventory)
        list_res = self.client.get(reverse("inventory:supplier_list"))
        self.assertEqual(list_res.status_code, 200)
        self.assertContains(list_res, "Chỉ xem")
        self.assertNotContains(list_res, "Thêm nhà cung cấp")
        self.assertNotContains(list_res, reverse("inventory:supplier_create"))
        self.assertNotContains(
            list_res, reverse("inventory:supplier_update", kwargs={"code": "NCC01"})
        )
        self.assertNotContains(
            list_res,
            reverse("inventory:supplier_discontinue", kwargs={"code": "NCC01"}),
        )
        self.assertNotContains(
            list_res, reverse("inventory:supplier_reactivate", kwargs={"code": "NCC02"})
        )
        self.assertNotContains(
            list_res, reverse("inventory:supplier_delete", kwargs={"code": "NCC01"})
        )

        detail_res = self.client.get(
            reverse("inventory:supplier_detail", kwargs={"code": "NCC01"})
        )
        self.assertEqual(detail_res.status_code, 200)
        self.assertNotContains(
            detail_res, reverse("inventory:supplier_update", kwargs={"code": "NCC01"})
        )
        self.assertNotContains(
            detail_res,
            reverse("inventory:supplier_discontinue", kwargs={"code": "NCC01"}),
        )
        self.assertNotContains(
            detail_res, reverse("inventory:supplier_delete", kwargs={"code": "NCC01"})
        )

        for url in self.write_urls:
            for method in ("get", "post"):
                with self.subTest(method=method, url=url):
                    res = getattr(self.client, method)(url)
                    self.assertEqual(res.status_code, 403)

    def test_admin_and_superuser_can_access_all_pages(self):
        for user in (self.admin, self.superuser):
            self.client.force_login(user)
            for url in self.read_urls + self.write_urls[:-1]:
                with self.subTest(user=user.username, url=url):
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, 200)

    def test_post_on_read_only_endpoints_returns_405_for_allowed_roles(self):
        for user in (self.admin, self.inventory):
            self.client.force_login(user)
            for url in self.read_urls:
                self.assertEqual(self.client.post(url).status_code, 405)


class SupplierListAndDetailTests(SupplierViewTestMixin, TestCase):
    def setUp(self):
        self.client.force_login(self.admin)
        self.list_url = reverse("inventory:supplier_list")

    def test_empty_state_message(self):
        res = self.client.get(self.list_url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Chưa có nhà cung cấp.")
        self.assertContains(res, "Thêm nhà cung cấp")

    def test_list_action_column_offers_only_edit(self):
        active = _make_supplier(code="NCC01")
        stopped = _make_supplier(
            code="NCC02",
            name="Nhà sách Đông Á",
            tax_code="0309998887",
            status=TrangThaiHopTac.NGUNG_HOP_TAC,
        )
        other_actions = [
            reverse(name, kwargs={"code": supplier.pk})
            for supplier in (active, stopped)
            for name in (
                "inventory:supplier_discontinue",
                "inventory:supplier_reactivate",
                "inventory:supplier_delete",
            )
        ]

        res = self.client.get(self.list_url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, ">Thao tác<")
        for supplier in (active, stopped):
            self.assertContains(
                res,
                reverse("inventory:supplier_update", kwargs={"code": supplier.pk}),
            )
        for url in other_actions:
            self.assertNotContains(res, url)
        # Status words also appear in the filter and badges, so buttons are
        # checked by URL above; only the removed generic labels are checked here.
        for label in (">Xem<", ">Xóa<"):
            self.assertNotContains(res, label)

        # The remaining actions stay on the detail page.
        detail = self.client.get(
            reverse("inventory:supplier_detail", kwargs={"code": active.pk})
        )
        self.assertContains(detail, "Ngừng hợp tác")
        self.assertContains(detail, "Xóa")

        # View-only inventory staff: no action column at all.
        self.client.force_login(self.inventory)
        inv_res = self.client.get(self.list_url)
        self.assertEqual(inv_res.status_code, 200)
        self.assertNotContains(inv_res, ">Thao tác<")
        self.assertNotContains(
            inv_res,
            reverse("inventory:supplier_update", kwargs={"code": active.pk}),
        )

    def test_search_filter_ordering_and_address_truncation(self):
        long_address = "Số 123 Đường Cách Mạng Tháng Tám, Phường Bến Thành, Quận 1, Thành phố Hồ Chí Minh"
        _make_supplier(
            code="NCC02",
            name="Nhà sách Đông Á",
            phone="0988777666",
            address=long_address,
            email=None,
            tax_code="0309998887",
            status=TrangThaiHopTac.NGUNG_HOP_TAC,
        )
        _make_supplier(
            code="NCC01",
            name="Công ty Phát hành Phương Nam",
            phone="0912345678",
            address="Quận 11, TP.HCM",
            email="pn@example.vn",
            tax_code="0301860552",
        )

        all_res = self.client.get(self.list_url)
        self.assertEqual([r["code"] for r in all_res.context["rows"]], ["NCC01", "NCC02"])
        self.assertContains(all_res, f'title="{long_address}"')

        # Code search (case-insensitive)
        res_code = self.client.get(self.list_url, {"q": "ncc01"})
        self.assertEqual([r["code"] for r in res_code.context["rows"]], ["NCC01"])

        # Diacritics- and case-insensitive name search including đ/Đ
        res_name = self.client.get(self.list_url, {"q": "dong a"})
        self.assertEqual([r["code"] for r in res_name.context["rows"]], ["NCC02"])

        # Phone search (formatted with spaces)
        res_phone = self.client.get(self.list_url, {"q": "0912 345"})
        self.assertEqual([r["code"] for r in res_phone.context["rows"]], ["NCC01"])

        # Tax code search
        res_tax = self.client.get(self.list_url, {"q": "0309998887"})
        self.assertEqual([r["code"] for r in res_tax.context["rows"]], ["NCC02"])

        # Status filter
        res_active = self.client.get(
            self.list_url, {"trang_thai": TrangThaiHopTac.DANG_HOP_TAC}
        )
        self.assertEqual([r["code"] for r in res_active.context["rows"]], ["NCC01"])
        res_inactive = self.client.get(
            self.list_url, {"trang_thai": TrangThaiHopTac.NGUNG_HOP_TAC}
        )
        self.assertEqual([r["code"] for r in res_inactive.context["rows"]], ["NCC02"])

        # Whitespace-only keyword counts as unfiltered
        res_blank = self.client.get(self.list_url, {"q": "   "})
        self.assertFalse(res_blank.context["is_filtered"])
        self.assertEqual(len(res_blank.context["rows"]), 2)

        # No match message
        res_none = self.client.get(self.list_url, {"q": "khong-ton-tai"})
        self.assertContains(res_none, "Không tìm thấy nhà cung cấp phù hợp.")

    def test_pagination_preserves_filter_params_and_uses_book_pagination(self):
        for i in range(1, 26):
            _make_supplier(
                code=f"NCC{i:02d}",
                name=f"Sách Việt {i:02d}",
                phone=f"09000000{i:02d}",
                tax_code=None,
                status=TrangThaiHopTac.DANG_HOP_TAC,
            )
        _make_supplier(
            code="NCC26",
            name="Sách Việt 26",
            phone="0900000026",
            tax_code=None,
            status=TrangThaiHopTac.NGUNG_HOP_TAC,
        )

        page1 = self.client.get(
            self.list_url,
            {"q": "sach viet", "trang_thai": TrangThaiHopTac.DANG_HOP_TAC},
        )
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(len(page1.context["rows"]), 20)
        self.assertContains(page1, 'class="pagination"')
        next_url = page1.context["next_page_url"]
        self.assertIn("q=sach+viet", next_url)
        self.assertIn("trang_thai=DANG_HOP_TAC", next_url)
        self.assertIn("page=2", next_url)

        page2 = self.client.get(next_url)
        self.assertEqual(len(page2.context["rows"]), 5)
        self.assertEqual(page2.context["rows"][0]["code"], "NCC21")
        self.assertEqual(page2.context["rows"][-1]["code"], "NCC25")

        # Out-of-range and non-integer pages clamp cleanly.
        self.assertEqual(
            self.client.get(self.list_url, {"page": "abc"}).context["page_obj"].number,
            1,
        )
        self.assertEqual(
            self.client.get(self.list_url, {"page": "999"}).context["page_obj"].number,
            2,
        )

    def test_sidebar_links_to_supplier_list_and_marks_it_active(self):
        res = self.client.get(self.list_url)
        items = [i for section in res.context["nav_sections"] for i in section["items"]]
        suppliers_item = next(i for i in items if i["slug"] == "suppliers")
        stock_item = next(i for i in items if i["slug"] == "stock")
        self.assertEqual(suppliers_item["url"], self.list_url)
        self.assertTrue(suppliers_item["is_active"])
        self.assertFalse(stock_item["is_active"])

    def test_not_found_pages_return_404_with_message(self):
        urls = [
            reverse("inventory:supplier_detail", kwargs={"code": "NCC999"}),
            reverse("inventory:supplier_update", kwargs={"code": "NCC999"}),
            reverse("inventory:supplier_discontinue", kwargs={"code": "NCC999"}),
            reverse("inventory:supplier_reactivate", kwargs={"code": "NCC999"}),
            reverse("inventory:supplier_delete", kwargs={"code": "NCC999"}),
        ]
        for url in urls:
            with self.subTest(url=url):
                res = self.client.get(url)
                self.assertEqual(res.status_code, 404)
                self.assertContains(res, "Không tìm thấy nhà cung cấp", status_code=404)


class SupplierCreateAndValidationTests(SupplierViewTestMixin, TestCase):
    def setUp(self):
        self.client.force_login(self.admin)
        self.create_url = reverse("inventory:supplier_create")

    def test_create_success_strips_normalizes_and_ignores_code_status(self):
        payload = self.valid_payload(
            ten_nha_cung_cap="  Công ty Sách Trẻ  ",
            so_dien_thoai=" 0912.345-678 ",
            dia_chi="  161B Lý Chính Thắng, Q.3  ",
            email="  tre@example.vn  ",
            ma_so_thue="  0301234567  ",
            ma_nha_cung_cap="HACK99",
            trang_thai_hop_tac=TrangThaiHopTac.NGUNG_HOP_TAC,
        )
        res = self.client.post(self.create_url, payload, follow=True)
        detail_url = reverse("inventory:supplier_detail", kwargs={"code": "NCC01"})
        self.assertRedirects(res, detail_url)
        self.assertContains(res, "Thêm nhà cung cấp thành công")

        supplier = NhaCungCap.objects.get(pk="NCC01")
        self.assertEqual(supplier.ten_nha_cung_cap, "Công ty Sách Trẻ")
        self.assertEqual(supplier.so_dien_thoai, "0912345678")
        self.assertEqual(supplier.dia_chi, "161B Lý Chính Thắng, Q.3")
        self.assertEqual(supplier.email, "tre@example.vn")
        self.assertEqual(supplier.ma_so_thue, "0301234567")
        self.assertEqual(supplier.trang_thai_hop_tac, TrangThaiHopTac.DANG_HOP_TAC)

    def test_empty_optional_fields_saved_as_null_and_same_name_phone_allowed(self):
        payload = self.valid_payload(email="   ", ma_so_thue="   ")
        res1 = self.client.post(self.create_url, payload)
        res2 = self.client.post(self.create_url, payload)
        self.assertEqual(res1.status_code, 302)
        self.assertEqual(res2.status_code, 302)
        s1 = NhaCungCap.objects.get(pk="NCC01")
        s2 = NhaCungCap.objects.get(pk="NCC02")
        self.assertIsNone(s1.email)
        self.assertIsNone(s1.ma_so_thue)
        self.assertIsNone(s2.email)
        self.assertIsNone(s2.ma_so_thue)
        self.assertEqual(s1.ten_nha_cung_cap, s2.ten_nha_cung_cap)
        self.assertEqual(s1.so_dien_thoai, s2.so_dien_thoai)

    def test_phone_validation_accepts_separators_and_rejects_invalid(self):
        for raw_phone in ("0912345678", "0912 345 678", "0912.345.678", "0912-345-678"):
            with self.subTest(valid_phone=raw_phone):
                res = self.client.post(
                    self.create_url,
                    self.valid_payload(so_dien_thoai=raw_phone, ma_so_thue=""),
                )
                self.assertEqual(res.status_code, 302)
                latest = NhaCungCap.objects.order_by("-ma_nha_cung_cap").first()
                self.assertEqual(latest.so_dien_thoai, "0912345678")

        for bad_phone in ("912345678", "09123456789", "abc", "091234567a", " . - "):
            with self.subTest(invalid_phone=bad_phone):
                res = self.client.post(
                    self.create_url,
                    self.valid_payload(so_dien_thoai=bad_phone, ma_so_thue=""),
                )
                self.assertEqual(res.status_code, 200)
                self.assertIn(
                    "Số điện thoại phải gồm 10 chữ số, bắt đầu bằng 0.",
                    res.context["form"].errors["so_dien_thoai"],
                )

    def test_required_max_length_and_email_validation(self):
        cases = [
            ({"ten_nha_cung_cap": "   "}, "ten_nha_cung_cap"),
            ({"ten_nha_cung_cap": "A" * 256}, "ten_nha_cung_cap"),
            ({"so_dien_thoai": "   "}, "so_dien_thoai"),
            ({"dia_chi": "   "}, "dia_chi"),
            ({"dia_chi": "B" * 256}, "dia_chi"),
            ({"email": "not-an-email"}, "email"),
            ({"email": f"a@{'b' * 252}.vn"}, "email"),
            ({"ma_so_thue": "1" * 65}, "ma_so_thue"),
        ]
        for overrides, field_name in cases:
            with self.subTest(overrides=overrides):
                res = self.client.post(self.create_url, self.valid_payload(**overrides))
                self.assertEqual(res.status_code, 200)
                self.assertIn(field_name, res.context["form"].errors)
        self.assertEqual(NhaCungCap.objects.count(), 0)

    def test_duplicate_tax_code_validation_and_integrity_error_race(self):
        _make_supplier(code="NCC01", tax_code="0101641781")
        res = self.client.post(
            self.create_url,
            self.valid_payload(ma_so_thue="  0101641781  "),
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Mã số thuế đã tồn tại.", res.context["form"].errors["ma_so_thue"])

        # Simulate race bypassing form validation and hitting DB unique constraint.
        with patch.object(
            supplier_services, "is_tax_code_duplicate", return_value=False
        ):
            with patch(
                "apps.inventory.supplier_forms.is_tax_code_duplicate",
                return_value=False,
            ):
                race_res = self.client.post(
                    self.create_url,
                    self.valid_payload(ma_so_thue="0101641781"),
                )
        self.assertEqual(race_res.status_code, 200)
        self.assertIn(
            "Mã số thuế đã tồn tại.",
            race_res.context["form"].errors["ma_so_thue"],
        )


class SupplierUpdateTests(SupplierViewTestMixin, TestCase):
    def setUp(self):
        self.client.force_login(self.admin)
        self.supplier = _make_supplier(code="NCC01", tax_code="0301111111")
        self.other = _make_supplier(code="NCC02", tax_code="0302222222")
        self.edit_url = reverse("inventory:supplier_update", kwargs={"code": "NCC01"})

    def test_update_self_tax_code_allowed_and_code_status_immutable(self):
        self.supplier.trang_thai_hop_tac = TrangThaiHopTac.NGUNG_HOP_TAC
        self.supplier.save(update_fields=["trang_thai_hop_tac"])
        token = self.get_token(self.edit_url)
        res = self.client.post(
            self.edit_url,
            self.valid_payload(
                supplier_token=token,
                ten_nha_cung_cap="Tên đã cập nhật",
                ma_so_thue="0301111111",
                email="",
                ma_nha_cung_cap="NCC99",
                trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC,
            ),
            follow=True,
        )
        self.assertRedirects(
            res, reverse("inventory:supplier_detail", kwargs={"code": "NCC01"})
        )
        self.assertContains(res, "Cập nhật nhà cung cấp thành công")
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.ten_nha_cung_cap, "Tên đã cập nhật")
        self.assertIsNone(self.supplier.email)
        self.assertEqual(
            self.supplier.trang_thai_hop_tac, TrangThaiHopTac.NGUNG_HOP_TAC
        )

    def test_update_duplicate_tax_code_and_integrity_error(self):
        token = self.get_token(self.edit_url)
        res = self.client.post(
            self.edit_url,
            self.valid_payload(supplier_token=token, ma_so_thue="0302222222"),
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Mã số thuế đã tồn tại.", res.context["form"].errors["ma_so_thue"])

        with patch.object(
            supplier_services, "is_tax_code_duplicate", return_value=False
        ):
            with patch(
                "apps.inventory.supplier_forms.is_tax_code_duplicate",
                return_value=False,
            ):
                race_res = self.client.post(
                    self.edit_url,
                    self.valid_payload(supplier_token=token, ma_so_thue="0302222222"),
                )
        self.assertEqual(race_res.status_code, 200)
        self.assertIn(
            "Mã số thuế đã tồn tại.",
            race_res.context["form"].errors["ma_so_thue"],
        )

    def test_tax_code_locked_when_referenced_by_related_model(self):
        rel = _build_fake_relation(counts_by_code={"NCC01": 2})
        with _patch_related_objects((rel,)):
            get_res = self.client.get(self.edit_url)
            self.assertEqual(get_res.status_code, 200)
            self.assertIn("readonly", get_res.context["form"].fields["ma_so_thue"].widget.attrs)
            token = _extract_hidden_input(get_res, "supplier_token")

            # Changing tax code (or clearing it) is refused, and the read-only input restores the stored value.
            for attempted in ("0309999999", ""):
                with self.subTest(attempted=attempted):
                    res = self.client.post(
                        self.edit_url,
                        self.valid_payload(
                            supplier_token=token,
                            ten_nha_cung_cap="Tên giữ lại khi bị từ chối",
                            ma_so_thue=attempted,
                        ),
                    )
                    self.assertEqual(res.status_code, 200)
                    self.assertIn(
                        supplier_services.TAX_CODE_LOCKED_MESSAGE,
                        res.context["form"].errors["ma_so_thue"],
                    )
                    self.assertEqual(
                        res.context["form"]["ma_so_thue"].value(), "0301111111"
                    )
                    self.assertEqual(
                        _extract_hidden_input(res, "ma_so_thue"), "0301111111"
                    )
                    self.assertEqual(
                        res.context["form"]["ten_nha_cung_cap"].value(),
                        "Tên giữ lại khi bị từ chối",
                    )
            self.supplier.refresh_from_db()
            self.assertEqual(self.supplier.ma_so_thue, "0301111111")

            # Keeping the same tax code allows editing other fields.
            ok_res = self.client.post(
                self.edit_url,
                self.valid_payload(
                    supplier_token=token,
                    ten_nha_cung_cap="Tên mới vẫn giữ MST",
                    ma_so_thue=" 0301111111 ",
                ),
            )
            self.assertEqual(ok_res.status_code, 302)
            self.supplier.refresh_from_db()
            self.assertEqual(self.supplier.ten_nha_cung_cap, "Tên mới vẫn giữ MST")

        # Supplier with NULL tax code also cannot assign a new tax code once referenced.
        no_tax = _make_supplier(code="NCC03", tax_code=None)
        no_tax_url = reverse("inventory:supplier_update", kwargs={"code": "NCC03"})
        rel_no_tax = _build_fake_relation(counts_by_code={"NCC03": 1})
        with _patch_related_objects((rel_no_tax,)):
            token_no_tax = self.get_token(no_tax_url)
            res_add_tax = self.client.post(
                no_tax_url,
                self.valid_payload(supplier_token=token_no_tax, ma_so_thue="0307777777"),
            )
            self.assertEqual(res_add_tax.status_code, 200)
            self.assertIn(
                supplier_services.TAX_CODE_LOCKED_MESSAGE,
                res_add_tax.context["form"].errors["ma_so_thue"],
            )
        no_tax.refresh_from_db()
        self.assertIsNone(no_tax.ma_so_thue)

    def test_tax_code_lock_enforced_when_reference_added_while_form_open(self):
        # Open the edit form while no business reference exists (tax code editable).
        get_res = self.client.get(self.edit_url)
        self.assertEqual(get_res.status_code, 200)
        self.assertNotIn(
            "readonly", get_res.context["form"].fields["ma_so_thue"].widget.attrs
        )
        token = _extract_hidden_input(get_res, "supplier_token")

        rel = _build_fake_relation(counts_by_code={"NCC01": 1})
        with _patch_related_objects((rel,)):
            # Submit both a changed tax code and a changed name after the reference appears.
            refused_res = self.client.post(
                self.edit_url,
                self.valid_payload(
                    supplier_token=token,
                    ten_nha_cung_cap="Tên mới sau khi phát sinh phiếu",
                    ma_so_thue="0309999999",
                ),
            )
            self.assertEqual(refused_res.status_code, 200)
            returned_form = refused_res.context["form"]
            self.assertIn(
                supplier_services.TAX_CODE_LOCKED_MESSAGE,
                returned_form.errors["ma_so_thue"],
            )
            self.assertIn("readonly", returned_form.fields["ma_so_thue"].widget.attrs)
            self.assertEqual(returned_form["ma_so_thue"].value(), "0301111111")
            self.assertEqual(
                _extract_hidden_input(refused_res, "ma_so_thue"), "0301111111"
            )
            self.assertNotContains(refused_res, "0309999999")

            # Resubmitting the returned form values succeeds and updates only the name.
            resubmit_payload = {
                name: _extract_hidden_input(refused_res, name)
                for name in (
                    "supplier_token",
                    "ten_nha_cung_cap",
                    "so_dien_thoai",
                    "dia_chi",
                    "email",
                    "ma_so_thue",
                )
            }
            ok_res = self.client.post(self.edit_url, resubmit_payload, follow=True)
            self.assertRedirects(
                ok_res, reverse("inventory:supplier_detail", kwargs={"code": "NCC01"})
            )
            self.assertContains(ok_res, supplier_services.UPDATE_SUCCESS_MESSAGE)

        self.supplier.refresh_from_db()
        self.assertEqual(
            self.supplier.ten_nha_cung_cap, "Tên mới sau khi phát sinh phiếu"
        )
        self.assertEqual(self.supplier.ma_so_thue, "0301111111")

    def test_tax_code_lock_enforced_in_service_on_race(self):
        token = self.get_token(self.edit_url)
        with patch(
            "apps.inventory.supplier_views.has_business_references",
            return_value=False,
        ):
            with patch.object(
                supplier_services, "has_business_references", return_value=True
            ):
                res = self.client.post(
                    self.edit_url,
                    self.valid_payload(
                        supplier_token=token,
                        ten_nha_cung_cap="Tên mới race",
                        ma_so_thue="0309999999",
                    ),
                )
        self.assertEqual(res.status_code, 200)
        self.assertIn(
            supplier_services.TAX_CODE_LOCKED_MESSAGE,
            res.context["form"].errors["ma_so_thue"],
        )
        self.assertIn("readonly", res.context["form"].fields["ma_so_thue"].widget.attrs)
        self.assertEqual(res.context["form"]["ma_so_thue"].value(), "0301111111")
        self.assertEqual(_extract_hidden_input(res, "ma_so_thue"), "0301111111")
        self.assertNotContains(res, "0309999999")
        self.assertEqual(res.context["form"]["ten_nha_cung_cap"].value(), "Tên mới race")
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.ma_so_thue, "0301111111")


class SupplierStatusTransitionTests(SupplierViewTestMixin, TestCase):
    def setUp(self):
        self.client.force_login(self.admin)
        self.supplier = _make_supplier(code="NCC01")
        self.detail_url = reverse("inventory:supplier_detail", kwargs={"code": "NCC01"})
        self.discontinue_url = reverse(
            "inventory:supplier_discontinue", kwargs={"code": "NCC01"}
        )
        self.reactivate_url = reverse(
            "inventory:supplier_reactivate", kwargs={"code": "NCC01"}
        )

    def test_discontinue_and_reactivate_lifecycle_logs_and_double_submit(self):
        # Already active -> reactivate GET redirects without reason prompt.
        already_active_res = self.client.get(self.reactivate_url, follow=True)
        self.assertRedirects(already_active_res, self.detail_url)
        self.assertContains(already_active_res, "Nhà cung cấp đang hợp tác")

        token = self.get_token(self.discontinue_url)
        # Blank and >255 reasons rejected.
        for bad_reason in ("", "   ", "L" * 256):
            res = self.client.post(
                self.discontinue_url,
                {"supplier_token": token, "ly_do": bad_reason},
            )
            self.assertEqual(res.status_code, 200)
            self.assertIn("ly_do", res.context["form"].errors)
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

        # Valid discontinue.
        res = self.client.post(
            self.discontinue_url,
            {"supplier_token": token, "ly_do": "  Giao hàng chậm nhiều lần  "},
            follow=True,
        )
        self.assertRedirects(res, self.detail_url)
        self.assertContains(res, "Ngừng hợp tác nhà cung cấp thành công")
        self.assertContains(res, "Giao hàng chậm nhiều lần")
        self.assertContains(res, "Quản trị An (sup_admin)")

        self.supplier.refresh_from_db()
        self.assertEqual(
            self.supplier.trang_thai_hop_tac, TrangThaiHopTac.NGUNG_HOP_TAC
        )
        log = NhatKyThaoTac.objects.get(
            loai_doi_tuong="NhaCungCap", ma_doi_tuong="NCC01"
        )
        self.assertEqual(log.hanh_dong, "NGUNG_HOP_TAC")
        self.assertEqual(log.ly_do, "Giao hàng chậm nhiều lần")
        self.assertEqual(log.tai_khoan, self.admin)
        self.assertEqual(
            json.loads(log.du_lieu_truoc),
            {"trang_thai_hop_tac": "DANG_HOP_TAC"},
        )
        self.assertEqual(
            json.loads(log.du_lieu_sau),
            {"trang_thai_hop_tac": "NGUNG_HOP_TAC"},
        )

        # Double submit with same token cannot log twice.
        dup_post = self.client.post(
            self.discontinue_url,
            {"supplier_token": token, "ly_do": "Gửi lặp"},
            follow=True,
        )
        self.assertRedirects(dup_post, self.detail_url)
        self.assertContains(dup_post, "Nhà cung cấp đã ngừng hợp tác")
        self.assertEqual(NhatKyThaoTac.objects.count(), 1)

        # GET discontinue on already-discontinued supplier asks no reason.
        dup_get = self.client.get(self.discontinue_url, follow=True)
        self.assertRedirects(dup_get, self.detail_url)
        self.assertContains(dup_get, "Nhà cung cấp đã ngừng hợp tác")

        # Reactivate with blank reason rejected.
        re_token = self.get_token(self.reactivate_url)
        bad_re = self.client.post(
            self.reactivate_url,
            {"supplier_token": re_token, "ly_do": "   "},
        )
        self.assertEqual(bad_re.status_code, 200)
        self.assertIn("ly_do", bad_re.context["form"].errors)

        # Valid reactivate.
        ok_re = self.client.post(
            self.reactivate_url,
            {"supplier_token": re_token, "ly_do": "Đã ký lại hợp đồng"},
            follow=True,
        )
        self.assertRedirects(ok_re, self.detail_url)
        self.assertContains(ok_re, "Hợp tác lại nhà cung cấp thành công")
        self.assertContains(ok_re, "Đã ký lại hợp đồng")
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.trang_thai_hop_tac, TrangThaiHopTac.DANG_HOP_TAC)
        latest = supplier_services.get_latest_status_log("NCC01")
        self.assertEqual(latest.hanh_dong, "HOP_TAC_LAI")
        self.assertEqual(
            json.loads(latest.du_lieu_truoc),
            {"trang_thai_hop_tac": "NGUNG_HOP_TAC"},
        )
        self.assertEqual(
            json.loads(latest.du_lieu_sau),
            {"trang_thai_hop_tac": "DANG_HOP_TAC"},
        )

        # Double submit reactivate writes no third log.
        dup_re = self.client.post(
            self.reactivate_url,
            {"supplier_token": re_token, "ly_do": "Lặp"},
            follow=True,
        )
        self.assertRedirects(dup_re, self.detail_url)
        self.assertContains(dup_re, "Nhà cung cấp đang hợp tác")
        self.assertEqual(NhatKyThaoTac.objects.count(), 2)

    def test_conditional_update_zero_rows_writes_no_audit_log(self):
        token = supplier_services.compute_supplier_identity_token("NCC01")
        with patch("django.db.models.query.QuerySet.update", return_value=0):
            with self.assertRaises(
                supplier_services.SupplierInvalidStatusTransitionError
            ):
                supplier_services.discontinue_supplier(
                    "NCC01", reason="Race", user=self.admin, expected_token=token
                )
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)


class SupplierDeleteAndStaleTests(SupplierViewTestMixin, TestCase):
    def setUp(self):
        self.client.force_login(self.admin)
        self.supplier = _make_supplier(code="NCC01", tax_code="0301111111")
        self.delete_url = reverse("inventory:supplier_delete", kwargs={"code": "NCC01"})
        self.list_url = reverse("inventory:supplier_list")

    def test_delete_unreferenced_supplier_logs_snapshot(self):
        token = self.get_token(self.delete_url, "confirm_token")
        res = self.client.post(
            self.delete_url, {"confirm_token": token}, follow=True
        )
        self.assertRedirects(res, self.list_url)
        self.assertContains(res, "Xóa nhà cung cấp thành công")
        self.assertFalse(NhaCungCap.objects.filter(pk="NCC01").exists())

        log = NhatKyThaoTac.objects.get(
            loai_doi_tuong="NhaCungCap", ma_doi_tuong="NCC01", hanh_dong="XOA"
        )
        self.assertEqual(log.tai_khoan, self.admin)
        self.assertIsNone(log.du_lieu_sau)
        snapshot = json.loads(log.du_lieu_truoc)
        self.assertEqual(snapshot["ma_nha_cung_cap"], "NCC01")
        self.assertEqual(snapshot["ma_so_thue"], "0301111111")
        self.assertEqual(snapshot["trang_thai_hop_tac"], "DANG_HOP_TAC")

    def test_delete_unreferenced_discontinued_supplier_allowed(self):
        self.supplier.trang_thai_hop_tac = TrangThaiHopTac.NGUNG_HOP_TAC
        self.supplier.save(update_fields=["trang_thai_hop_tac"])
        token = self.get_token(self.delete_url, "confirm_token")
        res = self.client.post(self.delete_url, {"confirm_token": token})
        self.assertEqual(res.status_code, 302)
        self.assertFalse(NhaCungCap.objects.filter(pk="NCC01").exists())

    def test_delete_blocked_when_referenced_keeps_status(self):
        rel = _build_fake_relation(counts_by_code={"NCC01": 1})
        with _patch_related_objects((rel,)):
            get_res = self.client.get(self.delete_url)
            self.assertEqual(get_res.status_code, 200)
            self.assertTrue(get_res.context["is_blocked"])
            self.assertContains(get_res, supplier_services.DELETE_BLOCKED_MESSAGE)
            token = _extract_hidden_input(get_res, "confirm_token")

            post_res = self.client.post(self.delete_url, {"confirm_token": token})
            self.assertEqual(post_res.status_code, 200)
            self.assertContains(post_res, supplier_services.DELETE_BLOCKED_MESSAGE)

        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.trang_thai_hop_tac, TrangThaiHopTac.DANG_HOP_TAC)
        self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_delete_catches_protected_and_integrity_error(self):
        for exc in (ProtectedError("blocked", set()), IntegrityError("fk error")):
            with self.subTest(exc=type(exc).__name__):
                token = self.get_token(self.delete_url, "confirm_token")
                with patch.object(NhaCungCap, "delete", side_effect=exc):
                    res = self.client.post(self.delete_url, {"confirm_token": token})
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, supplier_services.DELETE_BLOCKED_MESSAGE)
                self.assertTrue(NhaCungCap.objects.filter(pk="NCC01").exists())
                self.assertEqual(NhatKyThaoTac.objects.count(), 0)

    def test_stale_forms_rejected_after_audited_delete_and_code_reuse(self):
        edit_url = reverse("inventory:supplier_update", kwargs={"code": "NCC01"})
        discontinue_url = reverse(
            "inventory:supplier_discontinue", kwargs={"code": "NCC01"}
        )
        reactivate_url = reverse(
            "inventory:supplier_reactivate", kwargs={"code": "NCC01"}
        )

        old_edit_token = self.get_token(edit_url)
        old_discontinue_token = self.get_token(discontinue_url)
        # Discontinue briefly so a status log exists and we can capture reactivate token.
        supplier_services.discontinue_supplier(
            "NCC01",
            reason="Lý do cũ",
            user=self.admin,
            expected_token=old_discontinue_token,
        )
        old_reactivate_token = self.get_token(reactivate_url)
        old_delete_token = self.get_token(self.delete_url, "confirm_token")

        # Delete via audited service and create a brand-new supplier reusing NCC01.
        supplier_services.delete_supplier(
            "NCC01", user=self.admin, expected_token=old_delete_token
        )
        replacement = supplier_services.create_supplier(
            ten_nha_cung_cap="NCC Mới Tái Sử Dụng Mã",
            so_dien_thoai="0977666555",
            dia_chi="Đà Nẵng",
        )
        self.assertEqual(replacement.ma_nha_cung_cap, "NCC01")
        logs_before = NhatKyThaoTac.objects.count()

        # Reused code must not display the deleted supplier's previous status log.
        detail_res = self.client.get(
            reverse("inventory:supplier_detail", kwargs={"code": "NCC01"})
        )
        self.assertIsNone(detail_res.context["latest_status_log"])
        self.assertNotContains(detail_res, "Lý do cũ")

        # Stale update rejected.
        res_edit = self.client.post(
            edit_url,
            self.valid_payload(supplier_token=old_edit_token, ten_nha_cung_cap="Ghi đè"),
        )
        self.assertEqual(res_edit.status_code, 200)
        self.assertContains(res_edit, supplier_services.SUPPLIER_STALE_MESSAGE)

        # Stale discontinue rejected.
        res_disc = self.client.post(
            discontinue_url,
            {"supplier_token": old_discontinue_token, "ly_do": "Nhầm"},
        )
        self.assertEqual(res_disc.status_code, 200)
        self.assertContains(res_disc, supplier_services.SUPPLIER_STALE_MESSAGE)

        # Stale reactivate rejected.
        res_react = self.client.post(
            reactivate_url,
            {"supplier_token": old_reactivate_token, "ly_do": "Nhầm"},
        )
        self.assertEqual(res_react.status_code, 200)
        self.assertContains(res_react, supplier_services.SUPPLIER_STALE_MESSAGE)

        # Stale delete rejected.
        res_del = self.client.post(self.delete_url, {"confirm_token": old_delete_token})
        self.assertEqual(res_del.status_code, 200)
        self.assertContains(res_del, supplier_services.SUPPLIER_DELETE_STALE_MESSAGE)

        replacement.refresh_from_db()
        self.assertEqual(replacement.ten_nha_cung_cap, "NCC Mới Tái Sử Dụng Mã")
        self.assertEqual(replacement.trang_thai_hop_tac, TrangThaiHopTac.DANG_HOP_TAC)
        self.assertEqual(NhatKyThaoTac.objects.count(), logs_before)

    def test_stale_form_rejected_after_untracked_orm_delete(self):
        edit_url = reverse("inventory:supplier_update", kwargs={"code": "NCC01"})
        old_token = self.get_token(edit_url)
        NhaCungCap.objects.filter(pk="NCC01").delete()
        _make_supplier(code="NCC01", name="NCC Tạo Lại ORM", tax_code=None)

        res = self.client.post(
            edit_url,
            self.valid_payload(supplier_token=old_token, ten_nha_cung_cap="Ghi đè"),
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, supplier_services.SUPPLIER_STALE_MESSAGE)
        self.assertEqual(
            NhaCungCap.objects.get(pk="NCC01").ten_nha_cung_cap, "NCC Tạo Lại ORM"
        )

    def test_delete_stale_when_supplier_modified_before_confirm(self):
        token = self.get_token(self.delete_url, "confirm_token")
        self.supplier.ten_nha_cung_cap = "Đã đổi tên"
        self.supplier.save(update_fields=["ten_nha_cung_cap"])

        res = self.client.post(self.delete_url, {"confirm_token": token})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, supplier_services.SUPPLIER_DELETE_STALE_MESSAGE)
        self.assertTrue(NhaCungCap.objects.filter(pk="NCC01").exists())


class SupplierDatabaseErrorTests(SupplierViewTestMixin, TestCase):
    def setUp(self):
        self.client.force_login(self.admin)
        self.supplier = _make_supplier(code="NCC01")

    def test_get_database_errors_show_load_error(self):
        with patch(
            "apps.inventory.supplier_views.query_suppliers",
            side_effect=DatabaseError("db down"),
        ):
            res = self.client.get(reverse("inventory:supplier_list"))
            self.assertEqual(res.status_code, 200)
            self.assertContains(res, supplier_services.SUPPLIER_LOAD_ERROR_MESSAGE)

        for url_name in (
            "inventory:supplier_detail",
            "inventory:supplier_update",
            "inventory:supplier_discontinue",
            "inventory:supplier_delete",
        ):
            with self.subTest(url_name=url_name):
                with patch(
                    "apps.inventory.supplier_views.get_supplier",
                    side_effect=DatabaseError("db down"),
                ):
                    res = self.client.get(reverse(url_name, kwargs={"code": "NCC01"}))
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, supplier_services.SUPPLIER_LOAD_ERROR_MESSAGE)

    def test_post_database_errors_show_save_error_without_success(self):
        with patch(
            "apps.inventory.supplier_views.create_supplier",
            side_effect=DatabaseError("db down"),
        ):
            res = self.client.post(
                reverse("inventory:supplier_create"),
                self.valid_payload(ma_so_thue="0308888888"),
            )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, supplier_services.SAVE_ERROR_MESSAGE)
        self.assertNotContains(res, supplier_services.CREATE_SUCCESS_MESSAGE)

        edit_url = reverse("inventory:supplier_update", kwargs={"code": "NCC01"})
        token = self.get_token(edit_url)
        with patch(
            "apps.inventory.supplier_views.update_supplier",
            side_effect=DatabaseError("db down"),
        ):
            res = self.client.post(
                edit_url,
                self.valid_payload(supplier_token=token, ma_so_thue="0301111111"),
            )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, supplier_services.SAVE_ERROR_MESSAGE)
        self.assertNotContains(res, supplier_services.UPDATE_SUCCESS_MESSAGE)

        disc_url = reverse("inventory:supplier_discontinue", kwargs={"code": "NCC01"})
        with patch(
            "apps.inventory.supplier_views.discontinue_supplier",
            side_effect=DatabaseError("db down"),
        ):
            res = self.client.post(
                disc_url, {"supplier_token": token, "ly_do": "Tạm dừng"}
            )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, supplier_services.SAVE_ERROR_MESSAGE)
        self.assertNotContains(res, supplier_services.DISCONTINUE_SUCCESS_MESSAGE)

        del_url = reverse("inventory:supplier_delete", kwargs={"code": "NCC01"})
        del_token = self.get_token(del_url, "confirm_token")
        with patch(
            "apps.inventory.supplier_views.delete_supplier",
            side_effect=DatabaseError("db down"),
        ):
            res = self.client.post(del_url, {"confirm_token": del_token})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, supplier_services.SAVE_ERROR_MESSAGE)
        self.assertNotContains(res, supplier_services.DELETE_SUCCESS_MESSAGE)

    def test_status_confirm_failed_submit_has_at_most_one_alert_region(self):
        disc_url = reverse("inventory:supplier_discontinue", kwargs={"code": "NCC01"})
        token = self.get_token(disc_url, "supplier_token")
        res = self.client.post(disc_url, {"supplier_token": token, "ly_do": ""})
        self.assertEqual(res.status_code, 200)
        html = res.content.decode("utf-8")
        self.assertIn("Vui lòng kiểm tra 1 mục bên dưới", html)
        self.assertIn('href="#id_ly_do"', html)
        self.assertIn('role="group"', html)
        self.assertIn("data-error-summary-autofocus", html)
        self.assertLessEqual(html.count('role="alert"'), 1)


class SeedSuppliersCommandTests(TestCase):
    def test_seed_suppliers_is_idempotent(self):
        out1 = StringIO()
        call_command("seed_suppliers", stdout=out1)
        self.assertEqual(NhaCungCap.objects.count(), 5)
        for supplier in NhaCungCap.objects.all():
            self.assertEqual(supplier.trang_thai_hop_tac, TrangThaiHopTac.DANG_HOP_TAC)
            self.assertTrue(supplier_services.is_valid_phone(supplier.so_dien_thoai))

        out2 = StringIO()
        call_command("seed_suppliers", stdout=out2)
        self.assertEqual(NhaCungCap.objects.count(), 5)
        self.assertIn("Đã tạo 0", out2.getvalue())

    def test_seed_suppliers_skips_existing_tax_code_under_different_code(self):
        _make_supplier(code="NCC99", tax_code="0304132047")
        call_command("seed_suppliers", stdout=StringIO())
        self.assertEqual(NhaCungCap.objects.count(), 5)
        self.assertFalse(NhaCungCap.objects.filter(pk="NCC01").exists())


class SupplierUiRedesignTests(SupplierViewTestMixin, TestCase):
    def setUp(self):
        self.active = _make_supplier(
            code="NCC01",
            name="Công ty Phát hành sách Phương Nam",
            phone="0901234567",
            address="940 Đường 3/2, Phường 15, Quận 11, TP.HCM",
            email="lienhe@phuongnam.vn",
            tax_code="0301234567",
        )
        self.inactive = _make_supplier(
            code="NCC02",
            name="Nhà cung cấp Đã Ngừng",
            phone="0907654321",
            address="12 Lý Thường Kiệt, Hà Nội",
            email=None,
            tax_code="0307654321",
            status=TrangThaiHopTac.NGUNG_HOP_TAC,
        )
        supplier_services.discontinue_supplier(
            self.active.pk,
            reason="Tạm ngưng kiểm tra lịch sử",
            user=self.admin,
            expected_token=supplier_services.compute_supplier_identity_token(self.active.pk),
        )
        supplier_services.reactivate_supplier(
            self.active.pk,
            reason="Hợp tác trở lại",
            user=self.admin,
            expected_token=supplier_services.compute_supplier_identity_token(self.active.pk),
        )

    def test_list_primary_cell_cards_semantics_filters_and_view_only_role(self):
        self.client.force_login(self.admin)
        list_url = reverse("inventory:supplier_list")

        res = self.client.get(list_url)
        html = res.content.decode("utf-8")
        self.assertIn("list-filter-bar", html)
        self.assertIn("list-results-card", html)
        self.assertIn("list-table--cards", html)
        self.assertIn('role="table"', html)
        self.assertIn('role="columnheader"', html)
        self.assertIn('role="cell"', html)
        self.assertIn('data-label="SĐT"', html)
        self.assertIn('data-label="Email"', html)
        self.assertIn('data-label="Địa chỉ"', html)
        # Primary cell links the supplier name to detail and shows muted code below.
        detail_url = reverse("inventory:supplier_detail", kwargs={"code": self.active.pk})
        self.assertRegex(
            html,
            rf'<td[^>]*list-table__primary[^>]*>[\s\S]*?<a href="{re.escape(detail_url)}"[^>]*>{re.escape(self.active.ten_nha_cung_cap)}</a>[\s\S]*?{self.active.pk}',
        )
        # Clear button hidden when unfiltered or empty; shown when active or invalid.
        self.assertNotIn("Xóa điều kiện", html)
        self.assertNotIn("Xóa bộ lọc", html)
        empty_res = self.client.get(list_url, {"q": "   ", "trang_thai": ""})
        self.assertNotContains(empty_res, "Xóa bộ lọc")
        active_res = self.client.get(list_url, {"q": "Phương Nam"})
        self.assertContains(active_res, "Xóa bộ lọc")
        invalid_res = self.client.get(list_url, {"trang_thai": "KHONG_HOP_LE"})
        self.assertContains(invalid_res, "Xóa bộ lọc")

        # Inventory staff stays view-only with non-dot "Chỉ xem" badge and no edit action.
        self.client.force_login(self.inventory)
        inv_res = self.client.get(list_url)
        self.assertContains(inv_res, '<span class="badge badge--muted">Chỉ xem</span>', html=True)
        self.assertNotContains(inv_res, ">Thao tác<")
        self.assertNotContains(inv_res, "Thêm nhà cung cấp")

    def test_status_dot_badges_and_danger_button_rules_across_supplier_pages(self):
        self.client.force_login(self.admin)
        solid_danger_re = re.compile(r'class="[^"]*\bbtn--danger\b(?!-outline)')

        list_html = self.client.get(reverse("inventory:supplier_list")).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--success">Đang hợp tác</span>', list_html)
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng hợp tác</span>', list_html)
        self.assertNotIn("badge--danger", list_html)
        self.assertIsNone(solid_danger_re.search(list_html))

        # Detail pages (including status history) use dot badges and outlined delete button.
        active_detail = self.client.get(
            reverse("inventory:supplier_detail", kwargs={"code": self.active.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--success">Đang hợp tác</span>', active_detail)
        self.assertIn('<span class="badge badge--dot badge--success">Hợp tác lại</span>', active_detail)
        self.assertIn("btn--danger-outline", active_detail)
        self.assertIsNone(solid_danger_re.search(active_detail))

        inactive_detail = self.client.get(
            reverse("inventory:supplier_detail", kwargs={"code": self.inactive.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng hợp tác</span>', inactive_detail)
        self.assertNotIn("badge--danger", inactive_detail)
        self.assertIsNone(solid_danger_re.search(inactive_detail))

        # Edit form, delete confirm, and status confirm all use dot badges; only final confirm uses solid red.
        edit_html = self.client.get(
            reverse("inventory:supplier_update", kwargs={"code": self.inactive.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng hợp tác</span>', edit_html)
        self.assertIsNone(solid_danger_re.search(edit_html))

        delete_html = self.client.get(
            reverse("inventory:supplier_delete", kwargs={"code": self.inactive.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--neutral">Ngừng hợp tác</span>', delete_html)
        self.assertIsNotNone(solid_danger_re.search(delete_html))

        status_html = self.client.get(
            reverse("inventory:supplier_discontinue", kwargs={"code": self.active.pk})
        ).content.decode("utf-8")
        self.assertIn('<span class="badge badge--dot badge--success">Đang hợp tác</span>', status_html)
        # Discontinuing a supplier is reversible: uses primary button and warning alert box.
        self.assertIsNone(solid_danger_re.search(status_html))
        self.assertIn("btn--primary", status_html)
        self.assertIn('<div class="alert alert--warning" role="alert">', status_html)

        # Reactivating a supplier uses primary button and informational status box (role="status").
        reactivate_html = self.client.get(
            reverse("inventory:supplier_reactivate", kwargs={"code": self.inactive.pk})
        ).content.decode("utf-8")
        self.assertIsNone(solid_danger_re.search(reactivate_html))
        self.assertIn("btn--primary", reactivate_html)
        self.assertIn('<div class="alert alert--info" role="status">', reactivate_html)
        self.assertNotIn('role="alert"', reactivate_html)
