"""Biểu mẫu tra cứu tồn kho (CN11)."""

from django import forms

from apps.books.models import TrangThaiKinhDoanh


class TonKhoSearchForm(forms.Form):
    TINH_TRANG_CHOICES = (
        ("", "Tất cả"),
        ("het_hang", "Hết hàng (tồn = 0)"),
        ("con_hang", "Còn hàng (tồn > 0)"),
    )

    q = forms.CharField(
        label="Từ khóa",
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"placeholder": "Mã sách, tên sách hoặc ISBN", "type": "search"}),
    )
    trang_thai_kinh_doanh = forms.ChoiceField(
        label="Trạng thái kinh doanh",
        required=False,
        choices=(("", "Tất cả trạng thái"),) + tuple(TrangThaiKinhDoanh.choices),
        error_messages={"invalid_choice": "Trạng thái kinh doanh không hợp lệ."},
    )
    tinh_trang_ton = forms.ChoiceField(
        label="Tình trạng tồn",
        required=False,
        choices=TINH_TRANG_CHOICES,
        error_messages={"invalid_choice": "Tình trạng tồn không hợp lệ."},
    )

    def clean_q(self):
        return " ".join(self.cleaned_data.get("q", "").split())
