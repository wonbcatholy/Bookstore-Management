"""Shared forms for authentication and the UI-kit demonstration page."""

from django import forms
from django.contrib.auth.forms import AuthenticationForm, UsernameField
from django.contrib.auth import get_user_model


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
