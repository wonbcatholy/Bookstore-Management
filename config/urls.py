from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.common.urls")),
    path("accounts/", include("apps.accounts.urls", namespace="accounts")),
    path("books/", include("apps.books.urls", namespace="books")),
    path("inventory/", include("apps.inventory.urls", namespace="inventory")),
    path("customers/", include("apps.customers.urls", namespace="customers")),
    path("sales/", include("apps.sales.urls", namespace="sales")),
    path("reports/", include("apps.reports.urls", namespace="reports")),
]
