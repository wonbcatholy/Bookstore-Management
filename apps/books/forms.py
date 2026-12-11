"""Forms for book lookup and filtering (SRS CN06)."""

from django import forms

from apps.books.search import (
    COMBINE_AND,
    COMBINE_MODE_CHOICES,
    BookSearchCriteria,
)

MAX_KEYWORD_LENGTH = 255


class BookSearchForm(forms.Form):
    """Read-only GET filter form for searching books by keyword, category, and price."""

    q = forms.CharField(
        label="Từ khóa",
        required=False,
        max_length=MAX_KEYWORD_LENGTH,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Nhập tên sách hoặc tên tác giả...",
                "autocomplete": "off",
            }
        ),
        error_messages={
            "max_length": f"Từ khóa tìm kiếm không được vượt quá {MAX_KEYWORD_LENGTH} ký tự.",
        },
    )
    the_loai = forms.ChoiceField(
        label="Thể loại",
        required=False,
        choices=(("", "Tất cả thể loại"),),
        error_messages={
            "invalid_choice": "Thể loại đã chọn không tồn tại.",
        },
    )
    gia_tu = forms.IntegerField(
        label="Giá từ (VNĐ)",
        required=False,
        min_value=0,
        widget=forms.NumberInput(
            attrs={
                "placeholder": "VD: 50000",
                "min": "0",
                "step": "1",
            }
        ),
        error_messages={
            "invalid": "Giá từ phải là số nguyên hợp lệ.",
            "min_value": "Giá từ không được nhỏ hơn 0.",
        },
    )
    gia_den = forms.IntegerField(
        label="Giá đến (VNĐ)",
        required=False,
        min_value=0,
        widget=forms.NumberInput(
            attrs={
                "placeholder": "VD: 200000",
                "min": "0",
                "step": "1",
            }
        ),
        error_messages={
            "invalid": "Giá đến phải là số nguyên hợp lệ.",
            "min_value": "Giá đến không được nhỏ hơn 0.",
        },
    )
    ket_hop = forms.ChoiceField(
        label="Kết hợp điều kiện",
        required=False,
        choices=COMBINE_MODE_CHOICES,
        initial=COMBINE_AND,
        error_messages={
            "invalid_choice": "Kiểu kết hợp điều kiện không hợp lệ (chỉ chấp nhận AND hoặc OR).",
        },
    )

    def __init__(self, *args, category_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["the_loai"].choices = [("", "Tất cả thể loại"), *category_choices]

    def clean_ket_hop(self) -> str:
        value = self.cleaned_data.get("ket_hop")
        if not value:
            mutable_data = self.data.copy()
            mutable_data["ket_hop"] = COMBINE_AND
            self.data = mutable_data
            return COMBINE_AND
        return value

    def clean(self) -> dict:
        cleaned_data = super().clean()
        gia_tu = cleaned_data.get("gia_tu")
        gia_den = cleaned_data.get("gia_den")
        if (
            not self.errors
            and gia_tu is not None
            and gia_den is not None
            and gia_tu > gia_den
        ):
            cleaned_data["gia_tu"], cleaned_data["gia_den"] = gia_den, gia_tu
            mutable_data = self.data.copy()
            mutable_data["gia_tu"] = str(gia_den)
            mutable_data["gia_den"] = str(gia_tu)
            self.data = mutable_data
        return cleaned_data

    def to_criteria(self) -> BookSearchCriteria:
        """Convert validated form data into a ``BookSearchCriteria`` instance."""
        return BookSearchCriteria(
            raw_keyword=self.cleaned_data.get("q", ""),
            the_loai=self.cleaned_data.get("the_loai", ""),
            gia_tu=self.cleaned_data.get("gia_tu"),
            gia_den=self.cleaned_data.get("gia_den"),
            ket_hop=self.cleaned_data.get("ket_hop") or COMBINE_AND,
        )
