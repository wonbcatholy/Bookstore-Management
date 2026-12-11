"""Forms for CN09 supplier filtering, create/update, and status transitions."""

from django import forms
from django.core.validators import EmailValidator

from apps.inventory.models import NhaCungCap, TrangThaiHopTac
from apps.inventory.supplier_services import (
    DUPLICATE_TAX_CODE_MESSAGE,
    INVALID_EMAIL_MESSAGE,
    INVALID_PHONE_MESSAGE,
    MAX_ADDRESS_LENGTH,
    MAX_EMAIL_LENGTH,
    MAX_KEYWORD_LENGTH,
    MAX_NAME_LENGTH,
    MAX_REASON_LENGTH,
    MAX_TAX_CODE_LENGTH,
    TAX_CODE_LOCKED_MESSAGE,
    is_tax_code_duplicate,
    is_valid_phone,
    normalize_optional_text,
    normalize_phone,
)

SUPPLIER_STATUS_FILTER_CHOICES: tuple[tuple[str, str], ...] = (
    ("", "Tất cả"),
    *TrangThaiHopTac.choices,
)

TAX_CODE_LOCKED_HELP_TEXT = (
    "Không thể thay đổi mã số thuế vì nhà cung cấp đã phát sinh phiếu nhập."
)

_email_validator = EmailValidator(message=INVALID_EMAIL_MESSAGE)
_UNSET: object = object()


class SupplierFilterForm(forms.Form):
    """GET filter form matching code, name, phone, tax code, and status."""

    q = forms.CharField(
        label="Từ khóa",
        required=False,
        max_length=MAX_KEYWORD_LENGTH,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "Nhập mã, tên, SĐT hoặc mã số thuế...",
                "autocomplete": "off",
            }
        ),
        error_messages={
            "max_length": (
                f"Từ khóa tìm kiếm không được vượt quá {MAX_KEYWORD_LENGTH} ký tự."
            ),
        },
    )
    trang_thai = forms.ChoiceField(
        label="Trạng thái hợp tác",
        required=False,
        choices=SUPPLIER_STATUS_FILTER_CHOICES,
        initial="",
        error_messages={
            "invalid_choice": "Trạng thái hợp tác đã chọn không hợp lệ.",
        },
    )


class SupplierForm(forms.Form):
    """Create/update form for editable supplier attributes (no code or status)."""

    ten_nha_cung_cap = forms.CharField(
        label="Tên nhà cung cấp",
        required=True,
        max_length=MAX_NAME_LENGTH,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "maxlength": str(MAX_NAME_LENGTH),
                "placeholder": "Nhập tên nhà cung cấp...",
                "autocomplete": "off",
            }
        ),
        error_messages={
            "required": "Vui lòng nhập tên nhà cung cấp.",
            "max_length": (
                f"Tên nhà cung cấp không được vượt quá {MAX_NAME_LENGTH} ký tự."
            ),
        },
    )
    so_dien_thoai = forms.CharField(
        label="Số điện thoại",
        required=True,
        strip=True,
        help_text="Gồm 10 chữ số, bắt đầu bằng 0 (cho phép khoảng trắng, dấu chấm hoặc dấu gạch ngang).",
        widget=forms.TextInput(
            attrs={
                "placeholder": "Ví dụ: 0912 345 678",
                "inputmode": "tel",
                "autocomplete": "off",
            }
        ),
        error_messages={
            "required": "Vui lòng nhập số điện thoại.",
        },
    )
    dia_chi = forms.CharField(
        label="Địa chỉ",
        required=True,
        max_length=MAX_ADDRESS_LENGTH,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "maxlength": str(MAX_ADDRESS_LENGTH),
                "placeholder": "Nhập địa chỉ nhà cung cấp...",
                "autocomplete": "off",
            }
        ),
        error_messages={
            "required": "Vui lòng nhập địa chỉ.",
            "max_length": f"Địa chỉ không được vượt quá {MAX_ADDRESS_LENGTH} ký tự.",
        },
    )
    email = forms.CharField(
        label="Email",
        required=False,
        max_length=MAX_EMAIL_LENGTH,
        strip=True,
        widget=forms.EmailInput(
            attrs={
                "maxlength": str(MAX_EMAIL_LENGTH),
                "placeholder": "Nhập email liên hệ (không bắt buộc)...",
                "autocomplete": "off",
            }
        ),
        error_messages={
            "max_length": f"Email không được vượt quá {MAX_EMAIL_LENGTH} ký tự.",
        },
    )
    ma_so_thue = forms.CharField(
        label="Mã số thuế",
        required=False,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "maxlength": str(MAX_TAX_CODE_LENGTH),
                "placeholder": "Nhập mã số thuế (không bắt buộc)...",
                "autocomplete": "off",
            }
        ),
    )

    def __init__(
        self,
        *args,
        instance: NhaCungCap | None = None,
        supplier_token: str = "",
        tax_code_locked: bool = False,
        **kwargs,
    ):
        self.instance = instance
        self.tax_code_locked = bool(instance is not None and tax_code_locked)
        if instance is not None:
            initial = {
                "ten_nha_cung_cap": instance.ten_nha_cung_cap,
                "so_dien_thoai": instance.so_dien_thoai,
                "dia_chi": instance.dia_chi,
                "email": instance.email or "",
                "ma_so_thue": instance.ma_so_thue or "",
                "supplier_token": supplier_token,
            }
            initial.update(kwargs.get("initial") or {})
            kwargs["initial"] = initial

        super().__init__(*args, **kwargs)
        if instance is not None:
            self.fields["supplier_token"] = forms.CharField(
                required=False,
                widget=forms.HiddenInput(),
                initial=supplier_token,
            )
        if self.tax_code_locked:
            self.lock_tax_code_field()

    def _sync_locked_tax_code_value(self, stored_tax_code: str | None) -> None:
        stored_display = stored_tax_code or ""
        self.initial["ma_so_thue"] = stored_display
        if self.is_bound:
            mutable_data = self.data.copy()
            mutable_data[self.add_prefix("ma_so_thue")] = stored_display
            self.data = mutable_data

    def lock_tax_code_field(
        self,
        *,
        stored_tax_code=_UNSET,
        reset_bound_value: bool = False,
    ) -> None:
        """Render the tax-code input read-only with an explanatory hint."""
        self.tax_code_locked = True
        field = self.fields["ma_so_thue"]
        field.widget.attrs["readonly"] = "readonly"
        field.widget.attrs["aria-readonly"] = "true"
        field.help_text = TAX_CODE_LOCKED_HELP_TEXT
        if stored_tax_code is not _UNSET and self.instance is not None:
            self.instance.ma_so_thue = stored_tax_code
        if reset_bound_value:
            resolved = (
                (self.instance.ma_so_thue if self.instance is not None else None)
                if stored_tax_code is _UNSET
                else stored_tax_code
            )
            self._sync_locked_tax_code_value(resolved)

    def full_clean(self) -> None:
        try:
            super().full_clean()
        finally:
            if self.tax_code_locked and self.instance is not None and self.is_bound:
                self._sync_locked_tax_code_value(self.instance.ma_so_thue)

    def clean_so_dien_thoai(self) -> str:
        normalized = normalize_phone(self.cleaned_data["so_dien_thoai"])
        if not is_valid_phone(normalized):
            raise forms.ValidationError(INVALID_PHONE_MESSAGE, code="invalid")
        return normalized

    def clean_email(self) -> str | None:
        email = normalize_optional_text(self.cleaned_data.get("email"))
        if email is not None:
            _email_validator(email)
        return email

    def clean_ma_so_thue(self) -> str | None:
        if (
            self.instance is not None
            and self.tax_code_locked
            and self.add_prefix("ma_so_thue") not in self.data
        ):
            return self.instance.ma_so_thue

        tax_code = normalize_optional_text(self.cleaned_data.get("ma_so_thue"))
        if (
            self.instance is not None
            and self.tax_code_locked
            and tax_code != self.instance.ma_so_thue
        ):
            raise forms.ValidationError(TAX_CODE_LOCKED_MESSAGE, code="locked")

        if tax_code is not None and len(tax_code) > MAX_TAX_CODE_LENGTH:
            raise forms.ValidationError(
                f"Mã số thuế không được vượt quá {MAX_TAX_CODE_LENGTH} ký tự.",
                code="max_length",
            )

        exclude_code = self.instance.pk if self.instance is not None else None
        if tax_code is not None and is_tax_code_duplicate(
            tax_code, exclude_code=exclude_code
        ):
            raise forms.ValidationError(DUPLICATE_TAX_CODE_MESSAGE, code="duplicate")
        return tax_code


class SupplierStatusChangeForm(forms.Form):
    """Confirmation form capturing a required reason to discontinue or re-activate."""

    supplier_token = forms.CharField(required=False, widget=forms.HiddenInput())
    ly_do = forms.CharField(
        label="Lý do",
        required=True,
        max_length=MAX_REASON_LENGTH,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "maxlength": str(MAX_REASON_LENGTH),
            }
        ),
    )

    def __init__(
        self,
        *args,
        action_label_lower: str,
        supplier_token: str = "",
        **kwargs,
    ):
        if supplier_token:
            initial = {"supplier_token": supplier_token}
            initial.update(kwargs.get("initial") or {})
            kwargs["initial"] = initial
        super().__init__(*args, **kwargs)
        reason_field = self.fields["ly_do"]
        reason_field.label = f"Lý do {action_label_lower}"
        reason_field.widget.attrs["placeholder"] = (
            f"Nhập lý do {action_label_lower} nhà cung cấp này..."
        )
        reason_field.error_messages = {
            **reason_field.error_messages,
            "required": f"Vui lòng nhập lý do {action_label_lower}.",
            "max_length": (
                f"Lý do {action_label_lower} không được vượt quá "
                f"{MAX_REASON_LENGTH} ký tự."
            ),
        }
