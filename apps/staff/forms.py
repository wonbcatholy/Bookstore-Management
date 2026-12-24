from django import forms

from . import services
from .models import Employee

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
TIME = forms.TimeInput(attrs={"type": "time", "step": "1"}, format="%H:%M:%S")


class _SafeModelChoiceField(forms.ModelChoiceField):
    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped.isascii() or not stripped.isdigit() or len(stripped) > 18:
                raise forms.ValidationError(
                    self.error_messages["invalid_choice"],
                    code="invalid_choice",
                    params={"value": value},
                )
        try:
            return super().to_python(value)
        except OverflowError:
            raise forms.ValidationError(
                self.error_messages["invalid_choice"],
                code="invalid_choice",
                params={"value": value},
            )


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


class DateRangeForm(forms.Form):
    date_from = forms.DateField(label="Từ ngày", widget=DATE, required=False)
    date_to = forms.DateField(label="Đến ngày", widget=DATE, required=False)

    def __init__(self, *args, default_from=None, default_to=None, **kwargs):
        self.default_from = default_from
        self.default_to = default_to
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        if "date_from" in self.errors or "date_to" in self.errors:
            return cleaned
        date_from = cleaned.get("date_from")
        date_to = cleaned.get("date_to")
        if date_from or date_to:
            default_from, default_to = self.default_from, self.default_to
            if default_from is None or default_to is None:
                fallback_from, fallback_to = services.default_range()
                if default_from is None:
                    default_from = fallback_from
                if default_to is None:
                    default_to = fallback_to
            effective_from = date_from or default_from
            effective_to = date_to or default_to
            if effective_from and effective_to and effective_from > effective_to:
                self.add_error("date_to", "Đến ngày phải sau hoặc bằng Từ ngày.")
        return cleaned


class AttendanceFilterForm(DateRangeForm):
    employee = _SafeModelChoiceField(
        label="Nhân viên",
        queryset=Employee.objects.all(),
        required=False,
        empty_label="Tất cả nhân viên",
    )
    field_order = ["employee", "date_from", "date_to"]


class AdjustForm(forms.Form):
    employee = _SafeModelChoiceField(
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
