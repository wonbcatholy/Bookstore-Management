"""URL routing for the books application."""

from django.urls import path

from apps.books import views

app_name = "books"

urlpatterns = [
    path("", views.book_search, name="search"),
    path("<path:ma_sach>/", views.book_detail, name="detail"),
]
