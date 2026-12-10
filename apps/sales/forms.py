from django import forms


class QuantityForm(forms.Form):
    quantity = forms.IntegerField(
        label="Số lượng", min_value=1, max_value=2147483647,
        error_messages={
            "required": "Vui lòng nhập số lượng.",
            "invalid": "Số lượng phải là số nguyên dương.",
            "min_value": "Số lượng phải lớn hơn 0.",
        },
    )
