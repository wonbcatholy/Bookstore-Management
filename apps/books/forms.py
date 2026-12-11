"""Forms for book lookup (SRS CN06) and book management (SRS CN07)."""

from collections.abc import Collection

from django import forms
from django.forms.models import ModelChoiceIterator
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.safestring import mark_safe

from apps.books.models import NhaXuatBan, Sach, TacGia, TheLoai, TrangThaiSuDung
from apps.books.search import (
    COMBINE_AND,
    COMBINE_MODE_CHOICES,
    SORT_CHOICES,
    SORT_DEFAULT,
    SORT_PARAM_NAME,
    STATUS_FILTER_CHOICES,
    STATUS_PARAM_NAME,
    BookSearchCriteria,
    is_discontinued,
)
from apps.books.services import (
    DUPLICATE_ISBN_MESSAGE,
    MAX_BOOK_PRICE,
    MAX_REASON_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_YEAR_DIGITS,
    STRICT_INT_PATTERN,
    find_inactive_items,
    format_inactive_catalog_error,
    is_isbn_duplicate,
    is_valid_isbn,
    normalize_isbn,
)

MAX_KEYWORD_LENGTH = 255
MAX_RAW_ISBN_LENGTH = 64
DISCONTINUED_LOCKED_FIELDS: tuple[str, ...] = (
    "ten_sach",
    "isbn",
    "nam_xuat_ban",
    "gia_ban_hien_hanh",
    "tac_gia",
    "the_loai",
    "nha_xuat_ban",
)
# Spinner step for price inputs (VND); typed values need not be multiples of it.
PRICE_INPUT_STEP = "10000"


class _FallbackSortChoiceField(forms.ChoiceField):
    """ChoiceField that falls back to the default sort key for unrecognized values."""

    def to_python(self, value) -> str:
        normalized = super().to_python(value)
        return normalized if self.valid_value(normalized) else SORT_DEFAULT


class _FilterMultipleChoiceField(forms.MultipleChoiceField):
    """MultipleChoiceField ignoring blank values and deduplicating while keeping order."""

    def to_python(self, value) -> list[str]:
        items = super().to_python(value)
        return list(dict.fromkeys(item for item in items if item != ""))


class CategoryMultiSelectWidget(forms.CheckboxSelectMultiple):
    """Compact ``<details>`` dropdown of category checkboxes usable without JavaScript."""

    template_name = "books/category_multiselect.html"

    def __init__(
        self,
        *args,
        empty_label: str = "Tất cả",
        count_suffix: str = "thể loại",
        **kwargs,
    ):
        self.empty_label = empty_label
        self.count_suffix = count_suffix
        super().__init__(*args, **kwargs)

    def use_required_attribute(self, initial) -> bool:
        return False

    def render(self, name, value, attrs=None, renderer=None):
        attrs = attrs or {}
        is_disabled = bool(attrs.get("disabled") or self.attrs.get("disabled"))
        base_id = attrs.get("id") or f"id_{name}"
        label_id = f"{base_id}_label"

        if value is None:
            selected_set: set[str] = set()
        elif isinstance(value, (list, tuple, set, frozenset)):
            selected_set = {
                str(item) for item in value if item is not None and str(item) != ""
            }
        else:
            single = str(value)
            selected_set = {single} if single != "" else set()

        options = []
        selected_labels: list[str] = []
        for index, (opt_val, opt_label) in enumerate(self.choices):
            val_str = str(opt_val)
            label_str = str(opt_label)
            is_selected = val_str in selected_set
            if is_selected:
                selected_labels.append(label_str)
            options.append(
                {
                    "id": f"{base_id}_{index}",
                    "value": val_str,
                    "label": label_str,
                    "selected": is_selected,
                }
            )

        selected_count = len(selected_labels)
        if selected_count == 0:
            summary_text = self.empty_label
            summary_title = self.empty_label
        elif selected_count == 1:
            summary_text = selected_labels[0]
            summary_title = selected_labels[0]
        else:
            summary_text = f"{selected_count} {self.count_suffix}"
            summary_title = ", ".join(selected_labels)

        is_invalid = attrs.get("aria-invalid") == "true"
        described_by = attrs.get("aria-describedby", "")
        if is_invalid and not described_by:
            described_by = f"{base_id}_error"

        context = {
            "widget": {
                "name": name,
                "id": base_id,
                "label_id": label_id,
                "described_by": described_by,
                "is_invalid": is_invalid,
                "empty_label": self.empty_label,
                "count_suffix": self.count_suffix,
                "summary_text": summary_text,
                "summary_title": summary_title,
                "selected_count": selected_count,
                "options": options,
            }
        }
        return mark_safe(render_to_string(self.template_name, context))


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
    the_loai = _FilterMultipleChoiceField(
        label="Thể loại",
        required=False,
        choices=(),
        widget=CategoryMultiSelectWidget(),
        error_messages={
            "invalid_choice": "Thể loại đã chọn không tồn tại.",
            "invalid_list": "Thể loại đã chọn không tồn tại.",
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
                "step": PRICE_INPUT_STEP,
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
                "step": PRICE_INPUT_STEP,
            }
        ),
        error_messages={
            "invalid": "Giá đến phải là số nguyên hợp lệ.",
            "min_value": "Giá đến không được nhỏ hơn 0.",
        },
    )
    trang_thai = _FilterMultipleChoiceField(
        label="Trạng thái",
        required=False,
        choices=STATUS_FILTER_CHOICES,
        widget=CategoryMultiSelectWidget(count_suffix="trạng thái"),
        error_messages={
            "invalid_choice": "Trạng thái kinh doanh đã chọn không hợp lệ.",
            "invalid_list": "Trạng thái kinh doanh đã chọn không hợp lệ.",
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
    sap_xep = _FallbackSortChoiceField(
        label="Sắp xếp",
        required=False,
        choices=SORT_CHOICES,
        initial=SORT_DEFAULT,
    )

    def __init__(
        self,
        *args,
        category_choices=(),
        include_sort: bool = True,
        include_status: bool = True,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.fields["the_loai"].choices = list(category_choices)
        if not include_status:
            self.fields.pop(STATUS_PARAM_NAME, None)
        if not include_sort:
            self.fields.pop(SORT_PARAM_NAME, None)

    def clean_ket_hop(self) -> str:
        value = self.cleaned_data.get("ket_hop")
        if not value:
            mutable_data = self.data.copy()
            mutable_data["ket_hop"] = COMBINE_AND
            self.data = mutable_data
            return COMBINE_AND
        return value

    def clean_sap_xep(self) -> str:
        value = self.cleaned_data.get(SORT_PARAM_NAME, SORT_DEFAULT)
        if self.data.get(SORT_PARAM_NAME, SORT_DEFAULT) != value:
            mutable_data = self.data.copy()
            mutable_data[SORT_PARAM_NAME] = value
            self.data = mutable_data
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
            the_loai=tuple(self.cleaned_data.get("the_loai") or ()),
            gia_tu=self.cleaned_data.get("gia_tu"),
            gia_den=self.cleaned_data.get("gia_den"),
            trang_thai=tuple(self.cleaned_data.get(STATUS_PARAM_NAME) or ()),
            ket_hop=self.cleaned_data.get("ket_hop") or COMBINE_AND,
            sap_xep=self.cleaned_data.get(SORT_PARAM_NAME, SORT_DEFAULT),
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
        inactive_pks: set[str] = set()
        for obj in objects:
            is_inactive = obj.trang_thai_su_dung != TrangThaiSuDung.DANG_SU_DUNG
            if not is_inactive or obj.pk in allowed_inactive:
                if is_inactive:
                    inactive_pks.add(str(obj.pk))
                yield self.choice(obj)
        self.field.inactive_choice_pks = inactive_pks


class _CatalogChoiceMixin:
    iterator = CatalogChoiceIterator

    def __init__(self, *args, **kwargs):
        self.allowed_inactive_pks: set[str] = set()
        self.inactive_choice_pks: set[str] = set()
        self.prefetched_objects: list | None = None
        super().__init__(*args, **kwargs)

    def label_from_instance(self, obj) -> str:
        label = super().label_from_instance(obj)
        if obj.trang_thai_su_dung != TrangThaiSuDung.DANG_SU_DUNG:
            return f"{label} (Ngừng sử dụng)"
        return label


class RepeatableCatalogSelect(forms.SelectMultiple):
    """Render one native ``<select>`` row per selection, enhanced into a combobox via JS."""

    template_name = "books/repeatable_catalog_select.html"

    def __init__(
        self,
        *args,
        item_label: str,
        add_label: str,
        remove_label: str,
        empty_label: str,
        placeholder: str,
        duplicate_message: str,
        **kwargs,
    ):
        self.item_label = item_label
        self.add_label = add_label
        self.remove_label = remove_label
        self.empty_label = empty_label
        self.placeholder = placeholder
        self.duplicate_message = duplicate_message
        super().__init__(*args, **kwargs)

    def id_for_label(self, id_: str) -> str:
        return f"{id_}_0" if id_ else id_

    def use_required_attribute(self, initial) -> bool:
        return False

    def render(self, name, value, attrs=None, renderer=None):
        attrs = attrs or {}
        is_disabled = bool(attrs.get("disabled") or self.attrs.get("disabled"))
        base_id = attrs.get("id") or f"id_{name}"
        raw_choices = [
            (str(getattr(opt_val, "value", opt_val)), str(opt_label))
            for opt_val, opt_label in self.choices
        ]
        choices_field = getattr(self.choices, "field", None)
        inactive_pks = set(getattr(choices_field, "inactive_choice_pks", ()))

        if value is None:
            selected_values: list[str] = []
        elif isinstance(value, (list, tuple)):
            selected_values = [
                str(item).strip()
                for item in value
                if item is not None and str(item).strip()
            ]
        else:
            single = str(value).strip()
            selected_values = [single] if single else []

        if not selected_values:
            selected_values = [""]

        template_options = [
            {"value": opt_val, "label": opt_label}
            for opt_val, opt_label in raw_choices
            if opt_val not in inactive_pks
        ]
        rows = []
        for index, row_value in enumerate(selected_values):
            row_options = [
                {
                    "value": opt_val,
                    "label": opt_label,
                    "selected": opt_val == row_value,
                    "is_inactive": opt_val in inactive_pks,
                }
                for opt_val, opt_label in raw_choices
                if opt_val not in inactive_pks or opt_val == row_value
            ]
            rows.append(
                {
                    "id": f"{base_id}_{index}",
                    "value": row_value,
                    "options": row_options,
                }
            )

        context = {
            "widget": {
                "name": name,
                "base_id": base_id,
                "disabled": is_disabled,
                "described_by": attrs.get("aria-describedby", ""),
                "item_label": self.item_label,
                "add_label": self.add_label,
                "remove_label": self.remove_label,
                "empty_label": self.empty_label,
                "placeholder": self.placeholder,
                "duplicate_message": self.duplicate_message,
                "rows": rows,
                "template_options": template_options,
            }
        }
        return mark_safe(render_to_string(self.template_name, context))


class CatalogChoiceField(_CatalogChoiceMixin, forms.ModelChoiceField):
    """Single-select catalog field keeping full queryset for distinct AF-04 errors."""


class CatalogMultipleChoiceField(_CatalogChoiceMixin, forms.ModelMultipleChoiceField):
    """Multi-select catalog field ignoring empty rows and rejecting duplicate values."""

    def __init__(self, *args, duplicate_error_template: str = "", **kwargs):
        self.duplicate_error_template = (
            duplicate_error_template
            or "Giá trị bị trùng: {names}. Mỗi mục chỉ được chọn một lần."
        )
        super().__init__(*args, **kwargs)

    def _check_values(self, value):
        cleaned_pks: list[str] = []
        for raw in value:
            if raw is None:
                continue
            text = str(raw).strip()
            if text:
                cleaned_pks.append(text)

        if not cleaned_pks:
            if self.required:
                raise forms.ValidationError(
                    self.error_messages["required"], code="required"
                )
            return self.queryset.none()

        seen_pks: set[str] = set()
        duplicate_pks: list[str] = []
        for pk in cleaned_pks:
            if pk in seen_pks and pk not in duplicate_pks:
                duplicate_pks.append(pk)
            seen_pks.add(pk)

        qs = super()._check_values(cleaned_pks)
        if duplicate_pks:
            names_by_pk = {str(obj.pk): str(obj) for obj in qs}
            names = ", ".join(names_by_pk[pk] for pk in duplicate_pks if pk in names_by_pk)
            raise forms.ValidationError(
                self.duplicate_error_template.format(names=names),
                code="duplicate",
            )
        return qs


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
                "step": PRICE_INPUT_STEP,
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
        help_text='Gõ để tìm và chọn tác giả. Nhấn "Thêm tác giả" để gắn thêm.',
        duplicate_error_template=(
            "Tác giả bị trùng: {names}. Mỗi tác giả chỉ được chọn một lần."
        ),
        widget=RepeatableCatalogSelect(
            item_label="Tác giả",
            add_label="Thêm tác giả",
            remove_label="Xóa dòng tác giả",
            empty_label="— Chọn tác giả —",
            placeholder="Tìm và chọn tác giả...",
            duplicate_message=(
                "Tác giả bị trùng: {name}. Mỗi tác giả chỉ được chọn một lần."
            ),
        ),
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
        help_text='Gõ để tìm và chọn thể loại. Nhấn "Thêm thể loại" để gắn thêm.',
        duplicate_error_template=(
            "Thể loại bị trùng: {names}. Mỗi thể loại chỉ được chọn một lần."
        ),
        widget=RepeatableCatalogSelect(
            item_label="Thể loại",
            add_label="Thêm thể loại",
            remove_label="Xóa dòng thể loại",
            empty_label="— Chọn thể loại —",
            placeholder="Tìm và chọn thể loại...",
            duplicate_message=(
                "Thể loại bị trùng: {name}. Mỗi thể loại chỉ được chọn một lần."
            ),
        ),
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
        book_token: str = "",
        **kwargs,
    ):
        self.instance = instance
        self.is_discontinued_edit = instance is not None and is_discontinued(instance)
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
                "book_token": book_token,
                "form_status": instance.trang_thai_kinh_doanh,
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
        # Anchor the price spinner at 0 so arrows land on round amounts
        # (10.000, 20.000, ...); clean() still rejects prices below 1.
        self.fields["gia_ban_hien_hanh"].widget.attrs["min"] = "0"

        if instance is not None:
            self.fields["book_token"] = forms.CharField(
                required=False,
                widget=forms.HiddenInput(),
                initial=book_token,
            )
            self.fields["form_status"] = forms.CharField(
                required=False,
                widget=forms.HiddenInput(),
                initial=instance.trang_thai_kinh_doanh,
            )
            self.fields["nha_xuat_ban"].allowed_inactive_pks = {
                instance.nha_xuat_ban_id
            }
            self.fields["tac_gia"].allowed_inactive_pks = set(existing_author_pks)
            self.fields["the_loai"].allowed_inactive_pks = set(existing_category_pks)
            if self.is_discontinued_edit:
                for field_name in DISCONTINUED_LOCKED_FIELDS:
                    locked_field = self.fields[field_name]
                    locked_field.disabled = True
                    locked_field.required = False
                    locked_field.help_text = ""

    def full_clean(self) -> None:
        if not self.is_discontinued_edit:
            super().full_clean()
            return
        original_fields = self.fields
        self.fields = {
            name: field
            for name, field in original_fields.items()
            if name not in DISCONTINUED_LOCKED_FIELDS
        }
        try:
            super().full_clean()
        finally:
            self.fields = original_fields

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

    book_token = forms.CharField(required=False, widget=forms.HiddenInput())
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

    def __init__(self, *args, book_token: str = "", **kwargs):
        if book_token:
            initial = {"book_token": book_token}
            initial.update(kwargs.get("initial") or {})
            kwargs["initial"] = initial
        super().__init__(*args, **kwargs)
