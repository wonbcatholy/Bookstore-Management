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

    def get_url(self) -> str:
        if self.url_name:
            return reverse(self.url_name)
        return reverse("module_placeholder", kwargs={"slug": self.slug})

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
                roles=frozenset({SALES}),
            ),
            MenuItem(
                slug="invoices",
                label="Hóa đơn",
                srs="CN-14",
                roles=frozenset({ADMIN, SALES}),
                url_name="sales:invoice_list",
            ),
            MenuItem(
                slug="returns",
                label="Hủy và hoàn trả",
                srs="CN-17",
                roles=frozenset({ADMIN}),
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
            ),
            MenuItem(
                slug="loyalty",
                label="Khách hàng thân thiết",
                srs="CN-13",
                roles=frozenset({ADMIN, SALES}),
                url_name="customers:loyalty",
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
            ),
            MenuItem(
                slug="books",
                label="Quản lý sách",
                srs="CN-07",
                roles=frozenset({ADMIN, INVENTORY}),
                url_name="books:manage_list",
            ),
            MenuItem(
                slug="catalog",
                label="Danh mục sách",
                srs="CN-08",
                roles=frozenset({ADMIN, INVENTORY}),
                url_name="books:catalog_index",
            ),
            MenuItem(
                slug="suppliers",
                label="Nhà cung cấp",
                srs="CN-09",
                roles=frozenset({ADMIN, INVENTORY}),
                url_name="inventory:supplier_list",
            ),
            MenuItem(
                slug="imports",
                label="Phiếu nhập sách",
                srs="CN-10",
                roles=frozenset({ADMIN, INVENTORY}),
                url_name="inventory:import_list",
            ),
            MenuItem(
                slug="stock",
                label="Tồn kho",
                srs="CN-11",
                roles=frozenset({ADMIN, SALES, INVENTORY}),
                url_name="inventory:stock",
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
            ),
            MenuItem(
                slug="attendance",
                label="Quản lý chấm công",
                srs="CN-05",
                roles=frozenset({ADMIN}),
                url_name="staff:attendance_manage",
            ),
            MenuItem(
                slug="employees",
                label="Nhân viên",
                srs="CN-04",
                roles=frozenset({ADMIN}),
                url_name="staff:employee_list",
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
            ),
            MenuItem(
                slug="roles",
                label="Vai trò và phân quyền",
                srs="CN-03",
                roles=frozenset({ADMIN}),
                url_name="accounts:role_list",
            ),
            MenuItem(
                slug="reports",
                label="Thống kê và báo cáo",
                srs="CN-18",
                roles=frozenset({ADMIN}),
            ),
            MenuItem(
                slug="store-settings",
                label="Cấu hình cửa hàng",
                srs="CN-19",
                roles=frozenset({ADMIN}),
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
    if current_path == item_url:
        return True
    if item_url != "/" and item_url.endswith("/") and current_path.startswith(item_url):
        return True
    return False


def build_navigation_menu(user_roles: set[str], current_path: str = "") -> list[dict]:
    """Build filtered navigation sections for ``user_roles`` with active flags.

    Sections containing no visible items are omitted.
    """
    visible_sections: list[dict] = []
    max_active_len = 0
    for section in MENU_SECTIONS:
        visible_items = []
        for item in section.items:
            if not item.is_allowed(user_roles):
                continue
            url = item.get_url()
            matches = _is_path_active(url, current_path)
            if matches and len(url) > max_active_len:
                max_active_len = len(url)
            visible_items.append(
                {
                    "slug": item.slug,
                    "label": item.label,
                    "srs": item.srs,
                    "url": url,
                    "is_active": matches,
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
    if max_active_len:
        for section in visible_sections:
            for item in section["items"]:
                item["is_active"] = (
                    item["is_active"] and len(item["url"]) == max_active_len
                )
    return visible_sections
