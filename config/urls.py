from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("books/", include("apps.books.urls")),
    path("", include("apps.common.urls")),
    path("inventory/", include("apps.inventory.urls", namespace="inventory")),
    path("customers/", include("apps.customers.urls", namespace="customers")),
    path("sales/", include("apps.sales.urls", namespace="sales")),
    path("reports/", include("apps.reports.urls", namespace="reports")),
    path("", include("apps.accounts.urls")),
    path("", include("apps.staff.urls")),
]
