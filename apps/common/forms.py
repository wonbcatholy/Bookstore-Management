"""Shared forms, widgets, and locale-independent date/time fields."""

from datetime import date, datetime, time
import re

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UsernameField

DATE_DMY_PATTERN = re.compile(r"^([0-9]{2})/([0-9]{2})/([0-9]{4})$")
DATE_ISO_PATTERN = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$")
TIME_HM_PATTERN = re.compile(r"^([0-9]{2}):([0-9]{2})$")
TIME_HMS_PATTERN = re.compile(r"^([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?$")

INVALID_DATE_FORMAT_MESSAGE = (
    "Định dạng ngày không hợp lệ. Vui lòng nhập theo dd/mm/yyyy."
)
INVALID_TIME_HM_MESSAGE = (
    "Định dạng giờ không hợp lệ. Vui lòng nhập theo HH:MM (24 giờ, ví dụ 17:00)."
)
INVALID_TIME_HMS_MESSAGE = (
    "Định dạng giờ không hợp lệ. Vui lòng nhập theo HH:MM hoặc HH:MM:SS "
    "(24 giờ, ví dụ 17:00 hoặc 08:01:10)."
)


def format_dmy_date(value: date) -> str:
    """Format a ``date`` as zero-padded ``dd/mm/yyyy`` (safe for years < 1000)."""
    return f"{value.day:02d}/{value.month:02d}/{value.year:04d}"


def parse_dmy_date(
    raw_value: str,
    *,
    allow_iso: bool = False,
    error_message: str = INVALID_DATE_FORMAT_MESSAGE,
    code: str = "invalid",
) -> date | None:
    """Parse a strict ``dd/mm/yyyy`` date (and optionally ISO ``YYYY-MM-DD``)."""
    text = (raw_value or "").strip()
    if not text:
        return None
    dmy_match = DATE_DMY_PATTERN.fullmatch(text)
    if dmy_match:
        day, month, year = (
            int(dmy_match.group(1)),
            int(dmy_match.group(2)),
            int(dmy_match.group(3)),
        )
    elif allow_iso:
        iso_match = DATE_ISO_PATTERN.fullmatch(text)
        if not iso_match:
            raise forms.ValidationError(error_message, code=code)
        year, month, day = (
            int(iso_match.group(1)),
            int(iso_match.group(2)),
            int(iso_match.group(3)),
        )
    else:
        raise forms.ValidationError(error_message, code=code)
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise forms.ValidationError(error_message, code=code) from exc


def format_time_24(value: time, *, include_seconds: bool = False) -> str:
    """Format a ``time`` in 24-hour ``HH:MM`` or ``HH:MM:SS``."""
    if include_seconds:
        return f"{value.hour:02d}:{value.minute:02d}:{value.second:02d}"
    return f"{value.hour:02d}:{value.minute:02d}"


def parse_time_24(
    raw_value: str,
    *,
    allow_seconds: bool = False,
    error_message: str | None = None,
    code: str = "invalid",
) -> time | None:
    """Parse a strict 24-hour ``HH:MM`` (and optionally ``HH:MM:SS``) time string."""
    text = (raw_value or "").strip()
    if not text:
        return None
    pattern = TIME_HMS_PATTERN if allow_seconds else TIME_HM_PATTERN
    message = error_message or (
        INVALID_TIME_HMS_MESSAGE if allow_seconds else INVALID_TIME_HM_MESSAGE
    )
    match = pattern.fullmatch(text)
    if not match:
        raise forms.ValidationError(message, code=code)
    hour = int(match.group(1))
    minute = int(match.group(2))
    second = int(match.group(3)) if allow_seconds and match.group(3) is not None else 0
    try:
        return time(hour, minute, second)
    except ValueError as exc:
        raise forms.ValidationError(message, code=code) from exc


class DmyDateInput(forms.DateInput):
    """Locale-independent ``dd/mm/yyyy`` text input wired to the shared calendar picker."""

    def __init__(self, attrs=None, format="%d/%m/%Y"):
        default_attrs = {
            "placeholder": "dd/mm/yyyy",
            "inputmode": "numeric",
            "autocomplete": "off",
            "data-date-picker": "dmy",
        }
        if attrs:
            default_attrs.update(attrs)
        super().__init__(attrs=default_attrs, format=format)

    def format_value(self, value):
        if value == "" or value is None:
            return None
        if isinstance(value, datetime):
            return format_dmy_date(value.date())
        if isinstance(value, date):
            return format_dmy_date(value)
        return str(value)


class DmyDateField(forms.DateField):
    """Date field displaying ``dd/mm/yyyy`` and accepting both ``dd/mm/yyyy`` and ISO."""

    widget = DmyDateInput
    default_error_messages = {
        **forms.DateField.default_error_messages,
        "invalid": INVALID_DATE_FORMAT_MESSAGE,
    }

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if not isinstance(value, str):
            raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
        return parse_dmy_date(
            value,
            allow_iso=True,
            error_message=self.error_messages["invalid"],
            code="invalid",
        )


class Time24Input(forms.TimeInput):
    """Locale-independent 24-hour text time input (``HH:MM`` or ``HH:MM:SS``)."""

    def __init__(self, attrs=None, *, include_seconds: bool = False):
        self.include_seconds = include_seconds
        default_attrs = {
            "placeholder": "HH:MM hoặc HH:MM:SS" if include_seconds else "HH:MM",
            "inputmode": "numeric",
            "autocomplete": "off",
        }
        if attrs:
            default_attrs.update(attrs)
        fmt = "%H:%M:%S" if include_seconds else "%H:%M"
        super().__init__(attrs=default_attrs, format=fmt)

    def format_value(self, value):
        if value == "" or value is None:
            return None
        if isinstance(value, datetime):
            return format_time_24(value.time(), include_seconds=self.include_seconds)
        if isinstance(value, time):
            return format_time_24(value, include_seconds=self.include_seconds)
        return str(value)


class Time24Field(forms.TimeField):
    """24-hour time field accepting ``HH:MM`` (and optionally ``HH:MM:SS``)."""

    def __init__(
        self,
        *,
        allow_seconds: bool = False,
        widget=None,
        error_messages=None,
        **kwargs,
    ):
        self.allow_seconds = allow_seconds
        default_invalid = (
            INVALID_TIME_HMS_MESSAGE if allow_seconds else INVALID_TIME_HM_MESSAGE
        )
        merged_errors = {"invalid": default_invalid}
        if error_messages:
            merged_errors.update(error_messages)
        if widget is None:
            widget = Time24Input(include_seconds=allow_seconds)
        super().__init__(widget=widget, error_messages=merged_errors, **kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, datetime):
            return value.time()
        if isinstance(value, time):
            return value
        if not isinstance(value, str):
            raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
        return parse_time_24(
            value,
            allow_seconds=self.allow_seconds,
            error_message=self.error_messages["invalid"],
            code="invalid",
        )


def normalize_dmy_filter_display(
    form: forms.Form, field_names: tuple[str, ...]
) -> None:
    """Render valid bound GET filter date inputs as ``dd/mm/yyyy`` (even from ISO links)."""
    if not form.is_bound or form.errors:
        return
    updated: dict[str, str] = {}
    for name in field_names:
        value = form.cleaned_data.get(name)
        if isinstance(value, date):
            key = form.add_prefix(name)
            formatted = format_dmy_date(value)
            if form.data.get(key) != formatted:
                updated[key] = formatted
    if updated:
        data = form.data.copy()
        for key, formatted in updated.items():
            data[key] = formatted
        form.data = data


class LoginForm(AuthenticationForm):
    """Django AuthenticationForm with explicit Vietnamese labels and messages."""

    show_error_summary = False

    username = UsernameField(
        label="Tên đăng nhập hoặc Email",
        widget=forms.TextInput(
            attrs={
                "autofocus": True,
                "autocomplete": "username",
                "placeholder": "Nhập tên đăng nhập hoặc email",
            }
        ),
        error_messages={"required": "Vui lòng nhập tên đăng nhập."},
    )
    password = forms.CharField(
        label="Mật khẩu",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "current-password",
                "placeholder": "Nhập mật khẩu",
            }
        ),
        error_messages={"required": "Vui lòng nhập mật khẩu."},
    )

    error_messages = {
        "invalid_login": "Tên đăng nhập hoặc mật khẩu không đúng. Vui lòng thử lại.",
        "inactive": "Tài khoản này đang bị vô hiệu hóa. Vui lòng liên hệ quản trị viên.",
    }

    def clean(self):
        identifier = (self.cleaned_data.get("username") or "").strip()
        self.cleaned_data["username"] = identifier
        if identifier and "@" in identifier:
            User = get_user_model()
            matches = User.objects.filter(email__iexact=identifier)
            if matches.count() == 1:
                self.cleaned_data["username"] = matches.first().get_username()
        return super().clean()


class UiKitDemoForm(forms.Form):
    """Sample form rendered on /ui-kit/ to showcase form component states."""

    CATEGORY_CHOICES = (
        ("", "-- Chọn thể loại --"),
        ("van-hoc", "Văn học"),
        ("kinh-te", "Kinh tế"),
        ("cong-nghe", "Công nghệ thông tin"),
        ("thieu-nhi", "Thiếu nhi"),
    )

    book_title = forms.CharField(
        label="Tên sách",
        max_length=120,
        help_text="Nhập tên đầy đủ của đầu sách như trên bìa.",
        widget=forms.TextInput(attrs={"placeholder": "Ví dụ: Dế Mèn phiêu lưu ký"}),
        error_messages={"required": "Vui lòng nhập tên sách."},
    )
    isbn = forms.CharField(
        label="Mã ISBN",
        max_length=20,
        help_text="Định dạng gợi ý: 978-604-1-12345-6.",
        widget=forms.TextInput(attrs={"placeholder": "978-604-1-12345-6"}),
        error_messages={"required": "Vui lòng nhập mã ISBN."},
    )
    category = forms.ChoiceField(
        label="Thể loại",
        choices=CATEGORY_CHOICES,
        error_messages={"required": "Vui lòng chọn một thể loại."},
    )
    price = forms.IntegerField(
        label="Đơn giá (VNĐ)",
        min_value=1000,
        help_text="Đơn giá tối thiểu là 1.000 VNĐ.",
        widget=forms.NumberInput(attrs={"placeholder": "85000", "min": "1000", "step": "500"}),
        error_messages={
            "required": "Vui lòng nhập đơn giá.",
            "min_value": "Đơn giá phải lớn hơn hoặc bằng 1.000 VNĐ.",
            "invalid": "Đơn giá phải là số nguyên hợp lệ.",
        },
    )
    note = forms.CharField(
        label="Ghi chú",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Ghi chú thêm (không bắt buộc)"}),
    )
    is_active = forms.BooleanField(
        label="Đang kinh doanh",
        required=False,
    )
