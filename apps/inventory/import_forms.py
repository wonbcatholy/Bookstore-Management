"""Forms and line formset for CN10 import receipt filtering, drafts, and cancel."""

from datetime import date
import re

from django import forms
from django.forms import BaseFormSet, formset_factory

from apps.books.forms import CategoryMultiSelectWidget
from apps.books.search import format_vnd
from apps.books.services import STRICT_INT_PATTERN
from apps.inventory.import_services import (
    BOOK_NOT_FOUND_ERROR_MESSAGE,
    DUPLICATE_BOOK_ERROR_MESSAGE,
    INVALID_DATE_FORMAT_MESSAGE,
    INVALID_DATE_RANGE_MESSAGE,
    MAX_AMOUNT,
    MAX_BOOK_TITLE_FILTER_LENGTH,
    MAX_CANCEL_REASON_LENGTH,
    MAX_CODE_FILTER_LENGTH,
    MAX_IMPORT_LINES,
    MAX_IMPORT_LINES_ERROR_MESSAGE,
    MAX_QUANTITY,
    SUPPLIER_INACTIVE_ERROR_MESSAGE,
    SUPPLIER_NOT_FOUND_ERROR_MESSAGE,
    ImportLineInput,
)
from apps.inventory.models import NhaCungCap, PhieuNhap, TrangThaiPhieuNhap
from apps.inventory.supplier_services import (
    get_active_suppliers,
    is_supplier_active,
    normalize_optional_text,
)

DATE_DMY_PATTERN = re.compile(r"^([0-9]{2})/([0-9]{2})/([0-9]{4})$")
LINE_FORMSET_PREFIX = "lines"
LINE_FORMSET_ABSOLUTE_MAX = MAX_IMPORT_LINES + 50
LINE_FIELD_NAMES: tuple[str, str, str] = ("ma_sach", "so_luong", "don_gia_nhap")

RECEIPT_STATUS_FILTER_CHOICES: tuple[tuple[str, str], ...] = tuple(
    TrangThaiPhieuNhap.choices
)


class _StatusMultipleChoiceField(forms.MultipleChoiceField):
    """Multi-value status filter ignoring blanks and duplicates (same as book search)."""

    def to_python(self, value) -> list[str]:
        items = super().to_python(value)
        return list(dict.fromkeys(item for item in items if item != ""))


def parse_dmy_date(raw_value: str) -> date | None:
    """Strictly parse a ``dd/mm/yyyy`` date string, raising ``ValidationError`` otherwise."""
    text = (raw_value or "").strip()
    if not text:
        return None
    match = DATE_DMY_PATTERN.fullmatch(text)
    if not match:
        raise forms.ValidationError(INVALID_DATE_FORMAT_MESSAGE, code="invalid_date")
    day, month, year = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise forms.ValidationError(
            INVALID_DATE_FORMAT_MESSAGE, code="invalid_date"
        ) from exc


class ImportReceiptFilterForm(forms.Form):
    """GET filter form for searching import receipt history."""

    tu_ngay = forms.CharField(
        label="Từ ngày",
        required=False,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "placeholder": "dd/mm/yyyy",
                "inputmode": "numeric",
                "autocomplete": "off",
                "data-date-picker": "dmy",
            }
        ),
    )
    den_ngay = forms.CharField(
        label="Đến ngày",
        required=False,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "placeholder": "dd/mm/yyyy",
                "inputmode": "numeric",
                "autocomplete": "off",
                "data-date-picker": "dmy",
            }
        ),
    )
    ma_phieu = forms.CharField(
        label="Mã phiếu",
        required=False,
        max_length=MAX_CODE_FILTER_LENGTH,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "VD: PN01",
                "autocomplete": "off",
            }
        ),
        error_messages={
            "max_length": (
                f"Mã phiếu không được vượt quá {MAX_CODE_FILTER_LENGTH} ký tự."
            ),
        },
    )
    ten_sach = forms.CharField(
        label="Tên sách",
        required=False,
        max_length=MAX_BOOK_TITLE_FILTER_LENGTH,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "Nhập tên sách...",
                "autocomplete": "off",
            }
        ),
        error_messages={
            "max_length": (
                f"Tên sách không được vượt quá {MAX_BOOK_TITLE_FILTER_LENGTH} ký tự."
            ),
        },
    )
    trang_thai = _StatusMultipleChoiceField(
        label="Trạng thái",
        required=False,
        choices=RECEIPT_STATUS_FILTER_CHOICES,
        widget=CategoryMultiSelectWidget(count_suffix="trạng thái"),
        error_messages={
            "invalid_choice": "Trạng thái phiếu nhập đã chọn không hợp lệ.",
            "invalid_list": "Trạng thái phiếu nhập đã chọn không hợp lệ.",
        },
    )

    def clean_tu_ngay(self) -> date | None:
        return parse_dmy_date(self.cleaned_data.get("tu_ngay", ""))

    def clean_den_ngay(self) -> date | None:
        return parse_dmy_date(self.cleaned_data.get("den_ngay", ""))

    def clean(self) -> dict:
        cleaned = super().clean()
        from_date = cleaned.get("tu_ngay")
        to_date = cleaned.get("den_ngay")
        if from_date is not None and to_date is not None and from_date > to_date:
            raise forms.ValidationError(
                INVALID_DATE_RANGE_MESSAGE, code="invalid_date_range"
            )
        return cleaned


class ImportReceiptHeaderForm(forms.Form):
    """Editable header attributes (supplier, note) for creating/updating a draft."""

    ma_nha_cung_cap = forms.CharField(
        label="Nhà cung cấp",
        required=False,
        strip=True,
        widget=forms.Select(),
    )
    ghi_chu = forms.CharField(
        label="Ghi chú",
        required=False,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "Nhập ghi chú cho phiếu nhập (không bắt buộc)...",
            }
        ),
    )

    def __init__(
        self,
        *args,
        instance: PhieuNhap | None = None,
        version_token: str = "",
        active_suppliers: list[NhaCungCap] | None = None,
        **kwargs,
    ):
        self.instance = instance
        if instance is not None:
            initial = {
                "ma_nha_cung_cap": instance.ma_nha_cung_cap_id or "",
                "ghi_chu": instance.ghi_chu or "",
                "version_token": version_token,
            }
            initial.update(kwargs.get("initial") or {})
            kwargs["initial"] = initial

        super().__init__(*args, **kwargs)

        suppliers = (
            list(get_active_suppliers())
            if active_suppliers is None
            else list(active_suppliers)
        )
        choices: list[tuple[str, str]] = [
            ("", "— Chọn nhà cung cấp (không bắt buộc) —")
        ]
        active_ids: set[str] = set()
        for supplier in suppliers:
            active_ids.add(supplier.ma_nha_cung_cap)
            choices.append(
                (
                    supplier.ma_nha_cung_cap,
                    f"{supplier.ma_nha_cung_cap} – {supplier.ten_nha_cung_cap}",
                )
            )

        if (
            instance is not None
            and instance.ma_nha_cung_cap_id
            and instance.ma_nha_cung_cap_id not in active_ids
        ):
            current_supplier = instance.ma_nha_cung_cap
            if current_supplier is not None:
                choices.insert(
                    1,
                    (
                        current_supplier.ma_nha_cung_cap,
                        (
                            f"{current_supplier.ma_nha_cung_cap} – "
                            f"{current_supplier.ten_nha_cung_cap} (Ngừng hợp tác)"
                        ),
                    ),
                )

        self.fields["ma_nha_cung_cap"].widget.choices = choices
        if instance is not None:
            self.fields["version_token"] = forms.CharField(
                required=False,
                widget=forms.HiddenInput(),
                initial=version_token,
            )

    def clean_ma_nha_cung_cap(self) -> str | None:
        code = normalize_optional_text(self.cleaned_data.get("ma_nha_cung_cap"))
        if code is None:
            return None
        if self.instance is not None and code == self.instance.ma_nha_cung_cap_id:
            return code
        supplier = NhaCungCap.objects.filter(pk=code).first()
        if supplier is None:
            raise forms.ValidationError(
                SUPPLIER_NOT_FOUND_ERROR_MESSAGE, code="not_found"
            )
        if not is_supplier_active(supplier):
            raise forms.ValidationError(
                SUPPLIER_INACTIVE_ERROR_MESSAGE, code="inactive"
            )
        return supplier.ma_nha_cung_cap

    def clean_ghi_chu(self) -> str | None:
        return normalize_optional_text(self.cleaned_data.get("ghi_chu"))


# Longest accepted text for the numeric line inputs: the digits of the largest
# allowed value plus an optional leading "-" (so a negative value still gets the
# precise "không âm / lớn hơn 0" message). Checked before int() so that pasting a
# huge digit string returns a form error instead of a server error (Python
# refuses int() on strings longer than its digit limit).
MAX_QUANTITY_INPUT_LENGTH = len(str(MAX_QUANTITY)) + 1
MAX_PRICE_INPUT_LENGTH = len(str(MAX_AMOUNT)) + 1


def _parse_preview_int(raw_value, max_length: int) -> int | None:
    text = "" if raw_value is None else str(raw_value).strip()
    if len(text) > max_length or not STRICT_INT_PATTERN.fullmatch(text):
        return None
    return int(text)


class ImportReceiptLineForm(forms.Form):
    """One editable book line inside a draft import receipt."""

    ma_sach = forms.CharField(
        label="Sách",
        required=False,
        strip=True,
        widget=forms.Select(attrs={"data-line-book": ""}),
    )
    so_luong = forms.CharField(
        label="Số lượng",
        required=False,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "inputmode": "numeric",
                "placeholder": "VD: 10",
                "autocomplete": "off",
                "maxlength": str(MAX_QUANTITY_INPUT_LENGTH),
                "data-line-quantity": "",
            }
        ),
    )
    don_gia_nhap = forms.CharField(
        label="Đơn giá nhập (VNĐ)",
        required=False,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "inputmode": "numeric",
                "placeholder": "VD: 50000",
                "autocomplete": "off",
                "maxlength": str(MAX_PRICE_INPUT_LENGTH),
                "data-line-price": "",
            }
        ),
    )

    def __init__(
        self,
        *args,
        book_choices: list[tuple[str, str]] = (),
        valid_book_ids: frozenset[str] = frozenset(),
        **kwargs,
    ):
        self.valid_book_ids = valid_book_ids
        super().__init__(*args, **kwargs)
        self.fields["ma_sach"].widget.choices = [("", "— Chọn sách —"), *book_choices]

    @property
    def preview_line_total(self) -> int:
        qty = _parse_preview_int(self["so_luong"].value(), MAX_QUANTITY_INPUT_LENGTH)
        price = _parse_preview_int(self["don_gia_nhap"].value(), MAX_PRICE_INPUT_LENGTH)
        if qty is None or price is None or qty <= 0 or price < 0:
            return 0
        return qty * price

    @property
    def preview_line_total_display(self) -> str:
        return format_vnd(self.preview_line_total)

    def clean(self) -> dict:
        cleaned = super().clean()
        raw_book = (cleaned.get("ma_sach") or "").strip()
        raw_qty = (cleaned.get("so_luong") or "").strip()
        raw_price = (cleaned.get("don_gia_nhap") or "").strip()

        if not raw_book and not raw_qty and not raw_price:
            cleaned["is_blank"] = True
            return cleaned

        cleaned["is_blank"] = False

        if not raw_book:
            self.add_error("ma_sach", "Vui lòng chọn sách.")
        elif raw_book not in self.valid_book_ids:
            self.add_error("ma_sach", BOOK_NOT_FOUND_ERROR_MESSAGE)
        else:
            cleaned["parsed_book_code"] = raw_book

        parsed_qty: int | None = None
        if not raw_qty:
            self.add_error("so_luong", "Vui lòng nhập số lượng.")
        elif not STRICT_INT_PATTERN.fullmatch(raw_qty):
            self.add_error("so_luong", "Số lượng phải là số nguyên dương.")
        elif len(raw_qty) > MAX_QUANTITY_INPUT_LENGTH:
            formatted_max = f"{MAX_QUANTITY:,}".replace(",", ".")
            self.add_error("so_luong", f"Số lượng không được vượt quá {formatted_max}.")
        else:
            qty_value = int(raw_qty)
            if qty_value <= 0:
                self.add_error("so_luong", "Số lượng phải lớn hơn 0.")
            elif qty_value > MAX_QUANTITY:
                formatted_max = f"{MAX_QUANTITY:,}".replace(",", ".")
                self.add_error(
                    "so_luong", f"Số lượng không được vượt quá {formatted_max}."
                )
            else:
                parsed_qty = qty_value
                cleaned["parsed_so_luong"] = qty_value

        parsed_price: int | None = None
        if not raw_price:
            self.add_error("don_gia_nhap", "Vui lòng nhập đơn giá nhập.")
        elif not STRICT_INT_PATTERN.fullmatch(raw_price):
            self.add_error(
                "don_gia_nhap", "Đơn giá nhập phải là số nguyên không âm (VNĐ)."
            )
        elif len(raw_price) > MAX_PRICE_INPUT_LENGTH:
            self.add_error("don_gia_nhap", "Đơn giá nhập vượt quá giới hạn cho phép.")
        else:
            price_value = int(raw_price)
            if price_value < 0:
                self.add_error("don_gia_nhap", "Đơn giá nhập không được âm.")
            elif price_value > MAX_AMOUNT:
                self.add_error(
                    "don_gia_nhap", "Đơn giá nhập vượt quá giới hạn cho phép."
                )
            else:
                parsed_price = price_value
                cleaned["parsed_don_gia_nhap"] = price_value

        if parsed_qty is not None and parsed_price is not None:
            line_total = parsed_qty * parsed_price
            if line_total > MAX_AMOUNT:
                self.add_error("don_gia_nhap", "Thành tiền vượt quá giới hạn cho phép.")
            else:
                cleaned["parsed_thanh_tien"] = line_total

        return cleaned


class BaseImportReceiptLineFormSet(BaseFormSet):
    """Validates cross-row uniqueness, max line count, and total ignoring blank rows."""

    default_error_messages = {
        **BaseFormSet.default_error_messages,
        "too_many_forms": MAX_IMPORT_LINES_ERROR_MESSAGE,
    }

    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        kwargs["empty_permitted"] = False
        return kwargs

    def clean(self) -> None:
        seen_books: set[str] = set()
        non_blank_count = 0
        grand_total = 0
        for form in self.forms:
            cleaned = getattr(form, "cleaned_data", None)
            if not cleaned or cleaned.get("is_blank", True):
                continue
            non_blank_count += 1
            book_code = cleaned.get("parsed_book_code")
            if book_code:
                if book_code in seen_books:
                    form.add_error("ma_sach", DUPLICATE_BOOK_ERROR_MESSAGE)
                    continue
                seen_books.add(book_code)
            grand_total += cleaned.get("parsed_thanh_tien", 0)
            if grand_total > MAX_AMOUNT:
                raise forms.ValidationError(
                    "Tổng giá trị phiếu nhập vượt quá giới hạn cho phép."
                )
        if (
            non_blank_count > MAX_IMPORT_LINES
            and MAX_IMPORT_LINES_ERROR_MESSAGE not in self._non_form_errors
        ):
            raise forms.ValidationError(MAX_IMPORT_LINES_ERROR_MESSAGE)

    def get_line_inputs(self) -> list[ImportLineInput]:
        """Return validated non-blank line entries preserving submission order."""
        items: list[ImportLineInput] = []
        for form in self.forms:
            cleaned = getattr(form, "cleaned_data", None)
            if not cleaned or cleaned.get("is_blank", True):
                continue
            items.append(
                ImportLineInput(
                    ma_sach=cleaned["parsed_book_code"],
                    so_luong=cleaned["parsed_so_luong"],
                    don_gia_nhap=cleaned["parsed_don_gia_nhap"],
                )
            )
        return items

    @property
    def preview_grand_total_display(self) -> str:
        total = sum(form.preview_line_total for form in self.forms)
        return format_vnd(total)


ImportReceiptLineFormSet = formset_factory(
    ImportReceiptLineForm,
    formset=BaseImportReceiptLineFormSet,
    extra=0,
    can_delete=False,
    max_num=MAX_IMPORT_LINES,
    validate_max=True,
    absolute_max=LINE_FORMSET_ABSOLUTE_MAX,
)


class ImportReceiptCancelForm(forms.Form):
    """Confirmation form capturing the required reason when cancelling a draft."""

    ly_do_huy = forms.CharField(
        label="Lý do hủy phiếu",
        required=True,
        max_length=MAX_CANCEL_REASON_LENGTH,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "maxlength": str(MAX_CANCEL_REASON_LENGTH),
                "placeholder": "Nhập lý do hủy phiếu nhập này...",
            }
        ),
        error_messages={
            "required": "Vui lòng nhập lý do hủy phiếu.",
            "max_length": (
                f"Lý do hủy phiếu không được vượt quá {MAX_CANCEL_REASON_LENGTH} ký tự."
            ),
        },
    )
