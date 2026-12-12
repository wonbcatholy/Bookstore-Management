from django import forms

from .models import Employee

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
TIME = forms.TimeInput(attrs={"type": "time", "step": "1"}, format="%H:%M:%S")


class EmployeeForm(forms.Form):
    full_name = forms.CharField(label="Họ tên", max_length=150)
    phone = forms.CharField(
        label="SĐT (10 số)",
        max_length=15,
        widget=forms.TextInput(attrs={"placeholder": "Ví dụ: 0901234567"}),
    )
    hire_date = forms.DateField(label="Ngày vào làm", widget=DATE)
    citizen_id = forms.CharField(
        label="CCCD",
        max_length=12,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "9 hoặc 12 chữ số"}),
    )
    email = forms.CharField(
        label="Email",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "example@nhasach.vn"}),
    )
    address = forms.CharField(label="Địa chỉ", max_length=255, required=False)


class StopForm(forms.Form):
    reason = forms.CharField(
        label="Lý do ngừng hoạt động",
        max_length=255,
        widget=forms.TextInput(attrs={"placeholder": "Nhập lý do ngừng hoạt động"}),
    )
    stop_date = forms.DateField(label="Ngày nghỉ", widget=DATE)


class AttendanceFilterForm(forms.Form):
    employee = forms.ModelChoiceField(
        label="Nhân viên",
        queryset=Employee.objects.all(),
        required=False,
        empty_label="Tất cả nhân viên",
    )
    date_from = forms.DateField(label="Từ ngày", widget=DATE, required=False)
    date_to = forms.DateField(label="Đến ngày", widget=DATE, required=False)


class DateRangeForm(forms.Form):
    date_from = forms.DateField(label="Từ ngày", widget=DATE, required=False)
    date_to = forms.DateField(label="Đến ngày", widget=DATE, required=False)


class AdjustForm(forms.Form):
    employee = forms.ModelChoiceField(
        label="Nhân viên",
        queryset=Employee.objects.all(),
        empty_label="— Chọn nhân viên —",
    )
    work_date = forms.DateField(label="Ngày", widget=DATE)
    check_in = forms.TimeField(label="Giờ vào", widget=TIME)
    check_out = forms.TimeField(label="Giờ ra", widget=TIME)
    reason = forms.CharField(
        label="Lý do",
        max_length=255,
        widget=forms.TextInput(attrs={"placeholder": "Nhập lý do bổ sung / điều chỉnh"}),
    )
