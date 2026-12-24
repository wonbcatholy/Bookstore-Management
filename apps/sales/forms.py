"""Biểu mẫu bán hàng tại quầy (CN15), tra cứu hóa đơn (CN14 BF-02) và ghi nhận thanh toán (CN16)."""

from django import forms

from .models import PhuongThucThanhToan, TrangThaiThanhToan

DATE_INPUT = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
MAX_CART_QUANTITY = 2147483647


class QuantityForm(forms.Form):
    """Số lượng sách thêm hoặc cập nhật trong giỏ hàng tại quầy (CN15)."""

    quantity = forms.IntegerField(
        label="Số lượng",
        min_value=1,
        max_value=MAX_CART_QUANTITY,
        error_messages={
            "required": "Vui lòng nhập số lượng.",
            "invalid": "Số lượng phải là số nguyên dương.",
            "min_value": "Số lượng phải lớn hơn 0.",
            "max_value": f"Số lượng tối đa là {MAX_CART_QUANTITY:,}.".replace(",", "."),
        },
    )


class HoaDonSearchForm(forms.Form):
    TRANG_THAI_CHOICES = (("", "Tất cả trạng thái"),) + tuple(TrangThaiThanhToan.choices)

    q = forms.CharField(
        label="Từ khóa",
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={"placeholder": "Mã hóa đơn, tên hoặc SĐT khách hàng", "type": "search"}),
    )
    trang_thai = forms.ChoiceField(
        label="Thanh toán",
        required=False,
        choices=TRANG_THAI_CHOICES,
        error_messages={"invalid_choice": "Trạng thái lọc không hợp lệ."},
    )
    tu_ngay = forms.DateField(label="Từ ngày", required=False, widget=DATE_INPUT)
    den_ngay = forms.DateField(label="Đến ngày", required=False, widget=DATE_INPUT)

    def clean_q(self):
        return " ".join(self.cleaned_data.get("q", "").split())

    def clean(self):
        cleaned = super().clean()
        tu_ngay, den_ngay = cleaned.get("tu_ngay"), cleaned.get("den_ngay")
        if tu_ngay and den_ngay and tu_ngay > den_ngay:
            self.add_error("den_ngay", "Đến ngày phải sau hoặc bằng Từ ngày.")
        return cleaned


class ThanhToanForm(forms.Form):
    """CN16: chỉ nhập chữ số 0–9 (VNĐ), không dấu phân cách, không làm tròn (AF-04)."""

    phuong_thuc = forms.ChoiceField(
        label="Phương thức thanh toán",
        choices=PhuongThucThanhToan.choices,
        widget=forms.RadioSelect,
        error_messages={"required": "Vui lòng chọn phương thức thanh toán.", "invalid_choice": "Phương thức không hợp lệ."},
    )
    so_tien_khach_tra = forms.CharField(
        label="Số tiền khách trả (VNĐ)",
        max_length=15,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off", "pattern": "[0-9]*"}),
        error_messages={"required": "Vui lòng nhập số tiền khách trả."},
    )
    da_xac_nhan_nhan_tien = forms.BooleanField(
        label="Tôi đã kiểm tra nhận đúng, đủ tiền chuyển khoản",
        required=False,
    )

    def clean_so_tien_khach_tra(self):
        value = self.cleaned_data["so_tien_khach_tra"].strip()
        if not value.isascii() or not value.isdigit():
            raise forms.ValidationError("Chỉ nhập chữ số 0–9, không nhập dấu phân cách hoặc phần thập phân.")
        so_tien = int(value)
        if so_tien <= 0:
            raise forms.ValidationError("Số tiền phải lớn hơn 0.")
        return so_tien
