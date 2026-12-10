"""URL routing for the books application."""

from django.urls import path

from apps.books import views

app_name = "books"

urlpatterns = [
    path("", views.book_search, name="search"),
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
