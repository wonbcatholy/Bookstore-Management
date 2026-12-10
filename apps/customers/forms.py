"""Biểu mẫu thêm/sửa và tìm kiếm khách hàng (CN12)."""

import re

from django import forms
from django.core.validators import MaxLengthValidator

from .models import KhachHang, TrangThaiKhachHang


class KhachHangForm(forms.ModelForm):
    """Biểu mẫu hồ sơ khách hàng. Không có trường điểm (điểm do CN13 quản lý)."""

    class Meta:
        model = KhachHang
        fields = ("ho_ten", "so_dien_thoai", "email")
        labels = {
            "ho_ten": "Họ tên",
            "so_dien_thoai": "Số điện thoại",
            "email": "Email",
        }
        help_texts = {
            "so_dien_thoai": "Dùng để định danh khách hàng, không được trùng với hồ sơ khác.",
        }
        widgets = {
            "ho_ten": forms.TextInput(
                attrs={"placeholder": "Ví dụ: Nguyễn Văn An", "autocomplete": "off"}
            ),
            "so_dien_thoai": forms.TextInput(
                attrs={"placeholder": "0901234567", "inputmode": "tel", "autocomplete": "off"}
            ),
            "email": forms.EmailInput(
                attrs={"placeholder": "email@example.com", "autocomplete": "off"}
            ),
        }
        error_messages = {
            "ho_ten": {"required": "Vui lòng nhập họ tên khách hàng."},
            "so_dien_thoai": {"required": "Vui lòng nhập số điện thoại."},
            "email": {"invalid": "Email không đúng định dạng."},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Cho phép nhập có dấu cách/chấm/gạch; độ dài 11 chữ số được kiểm tra sau khi chuẩn hóa.
        sdt_field = self.fields["so_dien_thoai"]
        sdt_field.max_length = 20
        sdt_field.validators = [
            v for v in sdt_field.validators if not isinstance(v, MaxLengthValidator)
        ]
        sdt_field.widget.attrs["maxlength"] = "20"

    def clean_ho_ten(self):
        ho_ten = " ".join(self.cleaned_data["ho_ten"].split())
        if not ho_ten:
            raise forms.ValidationError("Vui lòng nhập họ tên khách hàng.")
        return ho_ten

    def clean_so_dien_thoai(self):
        # Bỏ khoảng trắng, dấu chấm, gạch ngang người dùng hay nhập.
        sdt = re.sub(r"[\s.\-]", "", self.cleaned_data["so_dien_thoai"])
        trung = KhachHang.objects.filter(so_dien_thoai=sdt)
        if self.instance.pk:
            trung = trung.exclude(pk=self.instance.pk)
        ho_so_trung = trung.first()
        if ho_so_trung:
            thong_bao = (
                f"Số điện thoại đã thuộc hồ sơ {ho_so_trung.ma_khach_hang} - {ho_so_trung.ho_ten}."
            )
            if not ho_so_trung.dang_hoat_dong:
                thong_bao += " Hồ sơ này đang ngừng hoạt động; vui lòng liên hệ Admin để kích hoạt lại thay vì tạo mới."
            raise forms.ValidationError(thong_bao)
        return sdt

    def clean_email(self):
        email = self.cleaned_data.get("email")
        return email.strip().lower() if email else None


class KhachHangSearchForm(forms.Form):
    """Điều kiện tìm kiếm: từ khóa (họ tên/SĐT/email) kết hợp trạng thái."""

    TRANG_THAI_CHOICES = (("", "Tất cả trạng thái"),) + tuple(TrangThaiKhachHang.choices)

    q = forms.CharField(
        label="Từ khóa",
        required=False,
        max_length=255,
        widget=forms.TextInput(
            attrs={"placeholder": "Họ tên, số điện thoại hoặc email", "type": "search"}
        ),
    )
    trang_thai = forms.ChoiceField(
        label="Trạng thái",
        required=False,
        choices=TRANG_THAI_CHOICES,
        error_messages={"invalid_choice": "Trạng thái lọc không hợp lệ."},
    )

    def clean_q(self):
        return " ".join(self.cleaned_data.get("q", "").split())


class NgungHoatDongForm(forms.Form):
    """CN12 BF-05: yêu cầu nhập lý do và xác nhận."""

    ly_do = forms.CharField(
        label="Lý do ngừng hoạt động",
        max_length=255,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Ví dụ: Khách yêu cầu ngừng sử dụng hồ sơ"}),
        error_messages={
            "required": "Vui lòng nhập lý do ngừng hoạt động.",
            "max_length": "Lý do tối đa 255 ký tự.",
        },
    )

    def clean_ly_do(self):
        ly_do = " ".join(self.cleaned_data["ly_do"].split())
        if not ly_do:
            raise forms.ValidationError("Vui lòng nhập lý do ngừng hoạt động.")
        return ly_do
