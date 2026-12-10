from django.contrib import admin
from .models import Attendance, AttendanceHistory, Employee

@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("code", "full_name", "phone", "status", "user")
    search_fields = ("code", "full_name", "phone", "email")
    list_filter = ("status",)

@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ("employee", "work_date", "check_in", "check_out")
    list_filter = ("work_date",)
    search_fields = ("employee__code", "employee__full_name")

@admin.register(AttendanceHistory)
class AttendanceHistoryAdmin(admin.ModelAdmin):
    list_display = ("attendance", "edited_by", "edited_at", "reason")
    readonly_fields = tuple(field.name for field in AttendanceHistory._meta.fields)
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False
