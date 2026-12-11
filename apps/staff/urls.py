from django.urls import path

from . import views

app_name = "staff"

urlpatterns = [
    # CN04
    path("employees/", views.employee_list, name="employee_list"),
    path("employees/new/", views.employee_create, name="employee_create"),
    path("employees/<int:pk>/", views.employee_detail, name="employee_detail"),
    path("employees/<int:pk>/edit/", views.employee_edit, name="employee_edit"),
    path("employees/<int:pk>/stop/", views.employee_stop, name="employee_stop"),
    # CN05
    path("attendance/", views.attendance_me, name="attendance_me"),
    path("attendance/check-in/", views.check_in, name="check_in"),
    path("attendance/check-out/", views.check_out, name="check_out"),
    path("attendance/manage/", views.attendance_manage, name="attendance_manage"),
    path("attendance/adjust/", views.attendance_adjust, name="attendance_adjust"),
]
