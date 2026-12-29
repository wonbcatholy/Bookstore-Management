"""Single-source-of-truth sidebar navigation configuration driven by Django Groups.

To replace a placeholder item with a real app view later, set ``url_name`` on
the corresponding ``MenuItem`` (for example, ``url_name="books:list"``).
"""

from dataclasses import dataclass

from django.urls import reverse

from apps.accounts.roles import ADMIN, INVENTORY, SALES


@dataclass(frozen=True)
class MenuItem:
    slug: str
    label: str
    srs: str | None = None
    roles: frozenset[str] | None = None  # None means any authenticated user.
    url_name: str | None = None  # None routes to /modules/<slug>/.
    extra_active_url_names: tuple[str, ...] = ()
    back_label: str | None = None

    def get_url(self) -> str:
        if self.url_name:
            return reverse(self.url_name)
        return reverse("module_placeholder", kwargs={"slug": self.slug})

    def get_active_urls(self) -> tuple[str, ...]:
        urls = [self.get_url()]
        for url_name in self.extra_active_url_names:
            urls.append(reverse(url_name))
        return tuple(urls)

    def get_back_label(self) -> str:
        if self.back_label:
            return self.back_label
        return f"Quay lại {self.label.lower()}"

    def is_allowed(self, user_roles: set[str]) -> bool:
        if self.roles is None:
            return True
        return bool(self.roles & user_roles)


@dataclass(frozen=True)
class MenuSection:
    title: str
    items: tuple[MenuItem, ...]


MENU_SECTIONS: tuple[MenuSection, ...] = (
    MenuSection(
        title="Tổng quan",
        items=(
            MenuItem(
                slug="dashboard",
                label="Bảng điều khiển",
                srs=None,
                roles=None,
                url_name="dashboard",
            ),
        ),
    ),
    MenuSection(
        title="Bán hàng",
        items=(
            MenuItem(
                slug="pos",
                label="Bán hàng tại quầy",
                srs="CN-15, CN-16",
                roles=frozenset({ADMIN, SALES}),
                url_name="sales:pos",
                back_label="Quay lại bán hàng tại quầy",
            ),
            MenuItem(
                slug="invoices",
                label="Hóa đơn",
                srs="CN-14",
                roles=frozenset({ADMIN, SALES}),
                url_name="sales:invoice_list",
                back_label="Quay lại danh sách hóa đơn",
            ),
            MenuItem(
                slug="returns",
                label="Hủy và hoàn trả",
                srs="CN-17",
                roles=frozenset({ADMIN}),
                url_name="sales:return_list",
            ),
        ),
    ),
    MenuSection(
        title="Khách hàng",
        items=(
            MenuItem(
                slug="customers",
                label="Khách hàng",
                srs="CN-12",
                roles=frozenset({ADMIN, SALES}),
                url_name="customers:list",
                back_label="Quay lại danh sách khách hàng",
            ),
            MenuItem(
                slug="loyalty",
                label="Khách hàng thân thiết",
                srs="CN-13",
                roles=frozenset({ADMIN, SALES}),
                url_name="customers:loyalty",
                back_label="Quay lại khách hàng thân thiết",
            ),
        ),
    ),
    MenuSection(
        title="Sách và kho",
        items=(
            MenuItem(
                slug="book-search",
                label="Tra cứu sách",
                srs="CN-06",
                roles=frozenset({ADMIN, SALES, INVENTORY}),
                url_name="books:search",
                back_label="Quay lại tra cứu sách",
            ),
            MenuItem(
                slug="books",
                label="Quản lý sách",
                srs="CN-07",
                roles=frozenset({ADMIN, INVENTORY}),
                url_name="books:manage_list",
                back_label="Quay lại quản lý sách",
            ),
            MenuItem(
                slug="catalog",
                label="Danh mục sách",
                srs="CN-08",
                roles=frozenset({ADMIN, INVENTORY}),
                url_name="books:catalog_index",
                back_label="Quay lại danh mục sách",
            ),
            MenuItem(
                slug="suppliers",
                label="Nhà cung cấp",
                srs="CN-09",
                roles=frozenset({ADMIN, INVENTORY}),
                url_name="inventory:supplier_list",
                back_label="Quay lại danh sách nhà cung cấp",
            ),
            MenuItem(
                slug="imports",
                label="Phiếu nhập sách",
                srs="CN-10",
                roles=frozenset({ADMIN, INVENTORY}),
                url_name="inventory:import_list",
                back_label="Quay lại danh sách phiếu nhập sách",
            ),
            MenuItem(
                slug="stock",
                label="Tồn kho",
                srs="CN-11",
                roles=frozenset({ADMIN, SALES, INVENTORY}),
                url_name="inventory:stock",
                back_label="Quay lại tồn kho",
            ),
        ),
    ),
    MenuSection(
        title="Nhân sự",
        items=(
            MenuItem(
                slug="my-attendance",
                label="Chấm công cá nhân",
                srs="CN-05",
                roles=frozenset({SALES, INVENTORY}),
                url_name="staff:attendance_me",
                back_label="Quay lại chấm công cá nhân",
            ),
            MenuItem(
                slug="attendance",
                label="Quản lý chấm công",
                srs="CN-05",
                roles=frozenset({ADMIN}),
                url_name="staff:attendance_manage",
                extra_active_url_names=("staff:attendance_adjust",),
                back_label="Quay lại quản lý chấm công",
            ),
            MenuItem(
                slug="employees",
                label="Nhân viên",
                srs="CN-04",
                roles=frozenset({ADMIN}),
                url_name="staff:employee_list",
                back_label="Quay lại danh sách nhân viên",
            ),
        ),
    ),
    MenuSection(
        title="Quản trị",
        items=(
            MenuItem(
                slug="user-accounts",
                label="Tài khoản",
                srs="CN-02",
                roles=frozenset({ADMIN}),
                url_name="accounts:user_list",
                back_label="Quay lại danh sách tài khoản",
            ),
            MenuItem(
                slug="roles",
                label="Vai trò và phân quyền",
                srs="CN-03",
                roles=frozenset({ADMIN}),
                url_name="accounts:role_list",
                back_label="Quay lại vai trò và phân quyền",
            ),
            MenuItem(
                slug="reports",
                label="Thống kê và báo cáo",
                srs="CN-18",
                roles=frozenset({ADMIN}),
                url_name="reports:dashboard",
            ),
            MenuItem(
                slug="store-settings",
                label="Cấu hình cửa hàng",
                srs="CN-19",
                roles=frozenset({ADMIN}),
                url_name="store_settings",
                back_label="Quay lại cấu hình cửa hàng",
            ),
        ),
    ),
)

PLACEHOLDER_ITEMS_BY_SLUG: dict[str, tuple[MenuSection, MenuItem]] = {
    item.slug: (section, item)
    for section in MENU_SECTIONS
    for item in section.items
    if item.url_name is None
}


def get_placeholder_item(slug: str) -> tuple[MenuSection, MenuItem] | None:
    """Look up a placeholder menu item and its parent section by ``slug``."""
    return PLACEHOLDER_ITEMS_BY_SLUG.get(slug)


def _is_path_active(item_url: str, current_path: str) -> bool:
    if not current_path or not item_url:
        return False
    if current_path == item_url:
        return True
    if item_url != "/" and item_url.endswith("/"):
        if current_path.startswith(item_url) or current_path == item_url.rstrip("/"):
            return True
    return False


def _extract_query_param(query_params, key: str) -> str:
    if query_params is None or not hasattr(query_params, "get"):
        return ""
    value = query_params.get(key)
    return value if isinstance(value, str) else ""


def _match_best_menu_item(current_path: str) -> tuple[str | None, str]:
    if not isinstance(current_path, str) or not current_path:
        return None, ""

    best_slug: str | None = None
    best_match_len = 0
    best_matched_url = ""

    for section in MENU_SECTIONS:
        for item in section.items:
            for active_url in item.get_active_urls():
                if (
                    _is_path_active(active_url, current_path)
                    and len(active_url) > best_match_len
                ):
                    best_slug = item.slug
                    best_match_len = len(active_url)
                    best_matched_url = active_url

    return best_slug, best_matched_url


def path_uses_navigation_query(current_path: str) -> bool:
    """Return True only when ``current_path`` inspects query params for menu state."""
    best_slug, best_matched_url = _match_best_menu_item(current_path)
    if best_slug == "book-search":
        return current_path not in (best_matched_url, best_matched_url.rstrip("/"))
    if best_slug == "customers":
        create_url = reverse("customers:create")
        return current_path not in (
            best_matched_url,
            best_matched_url.rstrip("/"),
            create_url,
            create_url.rstrip("/"),
        )
    return False


def _resolve_active_slug(
    allowed_slugs: set[str],
    current_path: str,
    query_params=None,
) -> str | None:
    best_slug, best_matched_url = _match_best_menu_item(current_path)
    if best_slug is None:
        return None

    # Book detail (/books/<ma_sach>/) opened from the management list passes
    # ?source=manage. Only trust it when the user's menu contains "Quản lý sách".
    if (
        best_slug == "book-search"
        and "books" in allowed_slugs
        and current_path not in (best_matched_url, best_matched_url.rstrip("/"))
        and _extract_query_param(query_params, "source") == "manage"
    ):
        return "books"

    # Customer subpages (/customers/<ma_khach_hang>/...) opened from the loyalty
    # list pass ?source=loyalty. Only trust it when the user's menu contains
    # "Khách hàng thân thiết".
    if (
        best_slug == "customers"
        and "loyalty" in allowed_slugs
        and path_uses_navigation_query(current_path)
        and _extract_query_param(query_params, "source") == "loyalty"
    ):
        return "loyalty"

    if best_slug in allowed_slugs:
        return best_slug
    return None


def build_navigation_menu(
    user_roles: set[str],
    current_path: str = "",
    query_params=None,
) -> list[dict]:
    """Build filtered navigation sections for ``user_roles`` with active flags.

    Sections containing no visible items are omitted. At most one item is
    marked active.
    """
    allowed_slugs = {
        item.slug
        for section in MENU_SECTIONS
        for item in section.items
        if item.is_allowed(user_roles)
    }
    active_slug = _resolve_active_slug(
        allowed_slugs,
        current_path,
        query_params=query_params,
    )

    visible_sections: list[dict] = []
    for section in MENU_SECTIONS:
        visible_items = []
        for item in section.items:
            if item.slug not in allowed_slugs:
                continue
            visible_items.append(
                {
                    "slug": item.slug,
                    "label": item.label,
                    "srs": item.srs,
                    "url": item.get_url(),
                    "back_label": item.get_back_label(),
                    "is_active": item.slug == active_slug,
                    "is_placeholder": item.url_name is None,
                }
            )
        if visible_items:
            visible_sections.append(
                {
                    "title": section.title,
                    "items": visible_items,
                }
            )
    return visible_sections


def resolve_not_found_back_link(
    nav_sections: list[dict],
    current_path: str = "",
) -> dict[str, str] | None:
    """Return a module-list back link for the 404 page, or ``None``.

    Only returns a link when ``current_path`` maps to a real (non-placeholder,
    non-dashboard) module already allowed in ``nav_sections``.
    """
    if not nav_sections or not isinstance(current_path, str) or not current_path:
        return None
    for section in nav_sections:
        for item in section.get("items", ()):
            if not item.get("is_active"):
                continue
            if item.get("slug") == "dashboard" or item.get("is_placeholder"):
                return None
            url = item.get("url")
            if not url or current_path == url:
                return None
            label = item.get("back_label") or f"Quay lại {item.get('label', '').lower()}"
            if not label.strip():
                return None
            return {
                "slug": item["slug"],
                "url": url,
                "label": label,
            }
    return None
