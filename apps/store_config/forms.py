from django import forms

from apps.common.forms import Time24Field

from .models import StoreConfig


class StoreConfigForm(forms.ModelForm):
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    amount_per_point = forms.RegexField(
        label="Số tiền để tích 1 điểm (VNĐ)",
        regex=r"\A[0-9]+\Z",
        max_length=10,
        widget=forms.TextInput(attrs={"inputmode": "numeric"}),
        error_messages={"invalid": "Nhập số nguyên dương."},
    )

    class Meta:
        model = StoreConfig
        fields = (
            "name", "address", "phone", "amount_per_point",
            "attendance_start", "attendance_end", "invoice_note",
        )
        field_classes = {
            "attendance_start": Time24Field,
            "attendance_end": Time24Field,
        }
        widgets = {
            "phone": forms.TextInput(attrs={"inputmode": "tel"}),
            "invoice_note": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["revision"] = self.instance.revision
        for name in ("attendance_start", "attendance_end"):
            self.fields[name].required = True

    def clean_amount_per_point(self):
        amount = int(self.cleaned_data["amount_per_point"])
        if not 1 <= amount <= 2147483647:
            raise forms.ValidationError("Nhập số nguyên dương tối đa 2.147.483.647.")
        return amount

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("attendance_start")
        end = cleaned.get("attendance_end")
        if start is not None and end is not None and start >= end:
            self.add_error("attendance_end", "Giờ kết thúc phải sau giờ bắt đầu.")
        return cleaned
