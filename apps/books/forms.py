"""Forms for book lookup (SRS CN06) and book management (SRS CN07)."""

from collections.abc import Collection
import re

from django import forms
from django.forms.models import ModelChoiceIterator
from django.utils import timezone

from apps.books.models import NhaXuatBan, Sach, TacGia, TheLoai, TrangThaiSuDung
from apps.books.search import (
    COMBINE_AND,
    COMBINE_MODE_CHOICES,
    BookSearchCriteria,
    is_discontinued,
)
from apps.books.services import (
    DUPLICATE_ISBN_MESSAGE,
    MAX_BOOK_PRICE,
    MAX_REASON_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_YEAR_DIGITS,
    find_inactive_items,
    format_inactive_catalog_error,
    is_isbn_duplicate,
    is_valid_isbn,
    normalize_isbn,
)

MAX_KEYWORD_LENGTH = 255
MAX_RAW_ISBN_LENGTH = 64
STRICT_INT_PATTERN = re.compile(r"^-?[0-9]+$")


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


class StrictIntegerField(forms.IntegerField):
    """Integer field rejecting decimals (including ``.0``) and optional digit overflow."""

    default_error_messages = {
        **forms.IntegerField.default_error_messages,
        "max_digits": "Giá trị vượt quá số chữ số cho phép.",
    }

    def __init__(self, *args, max_digits: int | None = None, **kwargs):
        self.max_digits = max_digits
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, (bool, float)):
            raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
        if isinstance(value, int):
            digits_text = str(abs(value))
            if (
                self.max_digits is not None
                and value > 0
                and len(digits_text) > self.max_digits
            ):
                raise forms.ValidationError(
                    self.error_messages["max_digits"], code="max_digits"
                )
            return value

        text = str(value).strip()
        if not text:
            return None
        if not STRICT_INT_PATTERN.fullmatch(text):
            raise forms.ValidationError(
                self.error_messages["invalid"], code="invalid"
            )
        is_negative = text.startswith("-")
        digits_text = text[1:] if is_negative else text
        stripped = digits_text.lstrip("0")
        if not stripped:
            return 0
        if (
            self.max_digits is not None
            and not is_negative
            and len(digits_text) > self.max_digits
        ):
            raise forms.ValidationError(
                self.error_messages["max_digits"], code="max_digits"
            )
        if (
            not is_negative
            and isinstance(self.max_value, int)
            and self.max_value >= 0
            and len(stripped) > len(str(self.max_value))
        ):
            raise forms.ValidationError(
                self.error_messages["max_value"],
                code="max_value",
                params={"limit_value": self.max_value},
            )
        if is_negative and isinstance(self.min_value, int):
            if self.min_value >= 0 or len(stripped) > len(str(abs(self.min_value))):
                raise forms.ValidationError(
                    self.error_messages["min_value"],
                    code="min_value",
                    params={"limit_value": self.min_value},
                )
        try:
            parsed = int(stripped)
        except ValueError as exc:
            raise forms.ValidationError(
                self.error_messages["invalid"], code="invalid"
            ) from exc
        return -parsed if is_negative else parsed


class CatalogChoiceIterator(ModelChoiceIterator):
    """Yield active catalog items plus existing inactive links on edit."""

    def __iter__(self):
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)
        allowed_inactive = self.field.allowed_inactive_pks
        if self.field.prefetched_objects is not None:
            objects = self.field.prefetched_objects
        else:
            queryset = self.queryset
            objects = (
                queryset
                if queryset._prefetch_related_lookups
                else queryset.iterator()
            )
        for obj in objects:
            if (
                obj.trang_thai_su_dung == TrangThaiSuDung.DANG_SU_DUNG
                or obj.pk in allowed_inactive
            ):
                yield self.choice(obj)


class _CatalogChoiceMixin:
    iterator = CatalogChoiceIterator

    def __init__(self, *args, **kwargs):
        self.allowed_inactive_pks: set[str] = set()
        self.prefetched_objects: list | None = None
        super().__init__(*args, **kwargs)

    def label_from_instance(self, obj) -> str:
        label = super().label_from_instance(obj)
        if obj.trang_thai_su_dung != TrangThaiSuDung.DANG_SU_DUNG:
            return f"{label} (Ngừng sử dụng)"
        return label


class CatalogChoiceField(_CatalogChoiceMixin, forms.ModelChoiceField):
    """Single-select catalog field keeping full queryset for distinct AF-04 errors."""


class CatalogMultipleChoiceField(_CatalogChoiceMixin, forms.ModelMultipleChoiceField):
    """Multi-select catalog field keeping full queryset for distinct AF-04 errors."""


class BookForm(forms.Form):
    """Form for creating and updating book information (SRS CN07 BF-02 / BF-03)."""

    ten_sach = forms.CharField(
        label="Tên sách",
        required=True,
        max_length=MAX_TITLE_LENGTH,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Nhập tên sách...",
                "maxlength": str(MAX_TITLE_LENGTH),
            }
        ),
        error_messages={
            "required": "Vui lòng nhập tên sách.",
            "max_length": f"Tên sách không được vượt quá {MAX_TITLE_LENGTH} ký tự.",
        },
    )
    isbn = forms.CharField(
        label="ISBN",
        required=True,
        max_length=MAX_RAW_ISBN_LENGTH,
        strip=True,
        help_text="Hỗ trợ ISBN-10 hoặc ISBN-13 (có thể nhập kèm dấu gạch ngang hoặc khoảng trắng).",
        widget=forms.TextInput(
            attrs={
                "placeholder": "VD: 978-0-306-40615-7",
                "autocomplete": "off",
            }
        ),
        error_messages={
            "required": "Vui lòng nhập ISBN.",
            "max_length": "ISBN không hợp lệ. Vui lòng nhập đúng định dạng ISBN-10 hoặc ISBN-13.",
        },
    )
    nam_xuat_ban = StrictIntegerField(
        label="Năm xuất bản",
        required=True,
        min_value=1,
        max_digits=MAX_YEAR_DIGITS,
        widget=forms.NumberInput(
            attrs={
                "placeholder": "VD: 2024",
                "min": "1",
                "step": "1",
            }
        ),
        error_messages={
            "required": "Vui lòng nhập năm xuất bản.",
            "invalid": "Năm xuất bản phải là số nguyên hợp lệ.",
            "min_value": "Năm xuất bản phải là số nguyên dương lớn hơn 0.",
            "max_digits": f"Năm xuất bản không được vượt quá {MAX_YEAR_DIGITS} chữ số.",
        },
    )
    gia_ban_hien_hanh = StrictIntegerField(
        label="Giá bán hiện hành (VNĐ)",
        required=True,
        min_value=1,
        max_value=MAX_BOOK_PRICE,
        widget=forms.NumberInput(
            attrs={
                "placeholder": "VD: 120000",
                "min": "1",
                "step": "1",
            }
        ),
        error_messages={
            "required": "Vui lòng nhập giá bán hiện hành.",
            "invalid": "Giá bán hiện hành phải là số nguyên hợp lệ.",
            "min_value": "Giá bán hiện hành phải là số nguyên dương lớn hơn 0.",
            "max_value": "Giá bán hiện hành vượt quá giới hạn cho phép.",
        },
    )
    tac_gia = CatalogMultipleChoiceField(
        label="Tác giả",
        queryset=TacGia.objects.none(),
        required=True,
        help_text="Giữ phím Ctrl (hoặc Cmd trên macOS) để chọn nhiều tác giả.",
        widget=forms.SelectMultiple(attrs={"size": "5"}),
        error_messages={
            "required": "Vui lòng chọn ít nhất một tác giả.",
            "invalid_list": "Danh sách tác giả không hợp lệ.",
            "invalid_choice": "Tác giả đã chọn không tồn tại.",
            "invalid_pk_value": "Tác giả đã chọn không tồn tại.",
        },
    )
    the_loai = CatalogMultipleChoiceField(
        label="Thể loại",
        queryset=TheLoai.objects.none(),
        required=True,
        help_text="Giữ phím Ctrl (hoặc Cmd trên macOS) để chọn nhiều thể loại.",
        widget=forms.SelectMultiple(attrs={"size": "5"}),
        error_messages={
            "required": "Vui lòng chọn ít nhất một thể loại.",
            "invalid_list": "Danh sách thể loại không hợp lệ.",
            "invalid_choice": "Thể loại đã chọn không tồn tại.",
            "invalid_pk_value": "Thể loại đã chọn không tồn tại.",
        },
    )
    nha_xuat_ban = CatalogChoiceField(
        label="Nhà xuất bản",
        queryset=NhaXuatBan.objects.none(),
        required=True,
        empty_label="— Chọn nhà xuất bản —",
        error_messages={
            "required": "Vui lòng chọn nhà xuất bản.",
            "invalid_choice": "Nhà xuất bản đã chọn không tồn tại.",
        },
    )
    mo_ta = forms.CharField(
        label="Mô tả",
        required=False,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "placeholder": "Nhập mô tả nội dung sách (không bắt buộc)...",
            }
        ),
    )

    def __init__(
        self,
        *args,
        instance: Sach | None = None,
        existing_author_pks: Collection[str] = (),
        existing_category_pks: Collection[str] = (),
        catalog: dict[str, list] | None = None,
        **kwargs,
    ):
        self.instance = instance
        if instance is not None:
            initial = {
                "ten_sach": instance.ten_sach,
                "isbn": instance.isbn,
                "nam_xuat_ban": instance.nam_xuat_ban,
                "gia_ban_hien_hanh": instance.gia_ban_hien_hanh,
                "tac_gia": list(existing_author_pks),
                "the_loai": list(existing_category_pks),
                "nha_xuat_ban": instance.nha_xuat_ban_id,
                "mo_ta": instance.mo_ta or "",
            }
            initial.update(kwargs.get("initial") or {})
            kwargs["initial"] = initial

        super().__init__(*args, **kwargs)
        self.fields["nha_xuat_ban"].queryset = NhaXuatBan.objects.order_by(
            "ten_nha_xuat_ban", "ma_nha_xuat_ban"
        )
        self.fields["tac_gia"].queryset = TacGia.objects.order_by(
            "ten_tac_gia", "ma_tac_gia"
        )
        self.fields["the_loai"].queryset = TheLoai.objects.order_by(
            "ten_the_loai", "ma_the_loai"
        )
        if catalog is not None:
            for field_name in ("nha_xuat_ban", "tac_gia", "the_loai"):
                self.fields[field_name].prefetched_objects = catalog[field_name]
        self.fields["nam_xuat_ban"].widget.attrs["max"] = str(
            timezone.localdate().year
        )

        if instance is not None:
            self.fields["nha_xuat_ban"].allowed_inactive_pks = {
                instance.nha_xuat_ban_id
            }
            self.fields["tac_gia"].allowed_inactive_pks = set(existing_author_pks)
            self.fields["the_loai"].allowed_inactive_pks = set(existing_category_pks)
            if is_discontinued(instance):
                price_field = self.fields["gia_ban_hien_hanh"]
                price_field.disabled = True
                price_field.required = False
                price_field.help_text = (
                    "Không thể thay đổi giá bán của sách đã ngừng kinh doanh."
                )

    def clean_isbn(self) -> str:
        normalized = normalize_isbn(self.cleaned_data["isbn"])
        if not normalized:
            raise forms.ValidationError("Vui lòng nhập ISBN.", code="required")
        if not is_valid_isbn(normalized):
            raise forms.ValidationError(
                "ISBN không hợp lệ. Vui lòng nhập đúng định dạng ISBN-10 hoặc ISBN-13.",
                code="invalid",
            )
        exclude_ma_sach = self.instance.pk if self.instance is not None else None
        if is_isbn_duplicate(normalized, exclude_ma_sach=exclude_ma_sach):
            raise forms.ValidationError(DUPLICATE_ISBN_MESSAGE, code="duplicate")
        return normalized

    def clean_nam_xuat_ban(self) -> int:
        year = self.cleaned_data["nam_xuat_ban"]
        current_year = timezone.localdate().year
        if year > current_year:
            raise forms.ValidationError(
                f"Năm xuất bản không được lớn hơn năm hiện tại ({current_year}).",
                code="future_year",
            )
        return year

    def clean_tac_gia(self) -> list[TacGia]:
        authors = list(self.cleaned_data["tac_gia"])
        inactive = find_inactive_items(
            authors, allowed_pks=self.fields["tac_gia"].allowed_inactive_pks
        )
        if inactive:
            raise forms.ValidationError(
                format_inactive_catalog_error("tác giả", inactive),
                code="inactive_catalog",
            )
        return authors

    def clean_the_loai(self) -> list[TheLoai]:
        categories = list(self.cleaned_data["the_loai"])
        inactive = find_inactive_items(
            categories, allowed_pks=self.fields["the_loai"].allowed_inactive_pks
        )
        if inactive:
            raise forms.ValidationError(
                format_inactive_catalog_error("thể loại", inactive),
                code="inactive_catalog",
            )
        return categories

    def clean_nha_xuat_ban(self) -> NhaXuatBan:
        publisher = self.cleaned_data["nha_xuat_ban"]
        inactive = find_inactive_items(
            [publisher], allowed_pks=self.fields["nha_xuat_ban"].allowed_inactive_pks
        )
        if inactive:
            raise forms.ValidationError(
                format_inactive_catalog_error("nhà xuất bản", inactive),
                code="inactive_catalog",
            )
        return publisher


class BookDiscontinueForm(forms.Form):
    """Confirmation form capturing the mandatory reason to discontinue a book."""

    ly_do = forms.CharField(
        label="Lý do ngừng kinh doanh",
        required=True,
        max_length=MAX_REASON_LENGTH,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "maxlength": str(MAX_REASON_LENGTH),
                "placeholder": "Nhập lý do ngừng kinh doanh đầu sách này...",
            }
        ),
        error_messages={
            "required": "Vui lòng nhập lý do ngừng kinh doanh.",
            "max_length": f"Lý do ngừng kinh doanh không được vượt quá {MAX_REASON_LENGTH} ký tự.",
        },
    )
