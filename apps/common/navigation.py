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
                roles=frozenset({ADMIN, SALES}),
                url_name="sales:pos",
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
                url_name="reports:dashboard",
            ),
            MenuItem(
                slug="store-settings",
                label="Cấu hình cửa hàng",
                srs="CN-19",
                roles=frozenset({ADMIN}),
                url_name="store_settings",
            ),
        ),
    ),
)

PLACEHOLDER_ITEMS_BY_SLUG: dict[str, tuple[MenuSection, MenuItem]] = {
    item.slug: (section, item)
    for section in MENU_SECTIONS
    for item in section.items
    if item.url_name is None or item.slug in {"reports", "returns"}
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


def build_navigation_menu(user_roles: set[str], current_path: str = "", *, query_params=None) -> list[dict]:
    """Build filtered navigation sections for ``user_roles`` with active flags.

    Sections containing no visible items are omitted.
    """
    visible_sections: list[dict] = []
    for section in MENU_SECTIONS:
        visible_items = []
        for item in section.items:
            if not item.is_allowed(user_roles):
                continue
            url = item.get_url()
            visible_items.append(
                {
                    "slug": item.slug,
                    "label": item.label,
                    "srs": item.srs,
                    "url": url,
                    "is_active": _is_path_active(url, current_path),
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
    items = [item for section in visible_sections for item in section["items"]]
    active = _active_slug(current_path, query_params, {item["slug"] for item in items})
    for item in items:
        item["is_active"] = item["slug"] == active
    return visible_sections


def path_uses_navigation_query(path: str) -> bool:
    if not isinstance(path, str):
        return False
    path = path.rstrip('/')
    return any(path.startswith(root + '/') and not any(path == p or path.startswith(p + '/') for p in excluded) for root, excluded in (('/books', ('/books/manage', '/books/catalog')), ('/customers', ('/customers/create', '/customers/loyalty'))))


def _active_slug(path, query_params, allowed):
    if not isinstance(path, str) or not path:
        return None
    path = path.rstrip('/') + '/'
    source = query_params.get('source') if query_params is not None else None
    if path.startswith('/attendance/adjust/'):
        return 'attendance' if 'attendance' in allowed else None
    if path_uses_navigation_query(path):
        if path.startswith('/books/') and source == 'manage' and 'books' in allowed:
            return 'books'
        if path.startswith('/customers/') and source == 'loyalty' and 'loyalty' in allowed:
            return 'loyalty'
    matches = [(len(item.get_url()), item.slug) for section in MENU_SECTIONS for item in section.items if _is_path_active(item.get_url(), path)]
    slug = max(matches)[1] if matches else None
    return slug if slug in allowed else None


def resolve_not_found_back_link(nav_sections, path):
    if not isinstance(path, str) or not path:
        return None
    labels = {'customers': 'Quay lại danh sách khách hàng', 'invoices': 'Quay lại danh sách hóa đơn', 'employees': 'Quay lại danh sách nhân viên', 'user-accounts': 'Quay lại danh sách tài khoản'}
    for section in nav_sections:
        for item in section.get('items', []):
            if item.get('is_active') and not item.get('is_placeholder') and item.get('slug') != 'dashboard':
                return {'url': item['url'], 'label': labels.get(item['slug'], 'Quay lại ' + item['label'].lower())}
    return None
