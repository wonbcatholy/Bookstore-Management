"""URL routing for the books application."""

from django.urls import path

from apps.books import catalog_views, views

app_name = "books"

urlpatterns = [
    path("", views.book_search, name="search"),
    path("catalog/", catalog_views.catalog_index, name="catalog_index"),
    path("catalog/<str:group>/", catalog_views.catalog_list, name="catalog_list"),
    path(
        "catalog/<str:group>/add/",
        catalog_views.catalog_create,
        name="catalog_create",
    ),
    path(
        "catalog/<str:group>/<path:code>/edit/",
        catalog_views.catalog_update,
        name="catalog_update",
    ),
    path(
        "catalog/<str:group>/<path:code>/discontinue/",
        catalog_views.catalog_discontinue,
        name="catalog_discontinue",
    ),
    path(
        "catalog/<str:group>/<path:code>/reactivate/",
        catalog_views.catalog_reactivate,
        name="catalog_reactivate",
    ),
    path(
        "catalog/<str:group>/<path:code>/delete/",
        catalog_views.catalog_delete,
        name="catalog_delete",
    ),
    path(
        "catalog/<str:group>/<path:code>/",
        catalog_views.catalog_detail,
        name="catalog_detail",
    ),
    path("manage/", views.book_manage_list, name="manage_list"),
    path("manage/add/", views.book_create, name="create"),
    path("manage/<path:ma_sach>/edit/", views.book_update, name="update"),
    path(
        "manage/<path:ma_sach>/discontinue/",
        views.book_discontinue,
        name="discontinue",
    ),
    path("manage/<path:ma_sach>/delete/", views.book_delete, name="delete"),
    path("<path:ma_sach>/", views.book_detail, name="detail"),
]
