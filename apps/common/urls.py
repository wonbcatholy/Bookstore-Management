"""URL routing for shared frontend and authentication endpoints."""

from django.contrib.auth import views as auth_views
from django.urls import path

from apps.common import views
from apps.common.forms import LoginForm
from apps.store_config.views import store_settings

urlpatterns = [
    path("", views.home, name="home"),
    path("health/", views.health_check, name="health_check"),
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="registration/login.html",
            authentication_form=LoginForm,
            redirect_authenticated_user=True,
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("modules/store-settings/", store_settings, name="store_settings"),
    path("modules/<slug:slug>/", views.module_placeholder, name="module_placeholder"),
    path("ui-kit/", views.ui_kit, name="ui_kit"),
]
