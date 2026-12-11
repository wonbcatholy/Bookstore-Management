"""Forms for CN08 book catalog filtering, create/update, and status transitions."""

from django import forms

from apps.books.catalog_services import (
    MAX_CATALOG_NAME_LENGTH,
    MAX_REASON_LENGTH,
    CatalogSpec,
    get_item_name,
    is_catalog_name_duplicate,
)
from apps.books.forms import MAX_KEYWORD_LENGTH
from apps.books.models import TrangThaiSuDung

CATALOG_STATUS_FILTER_CHOICES: tuple[tuple[str, str], ...] = (
    ("", "Tất cả"),
    *TrangThaiSuDung.choices,
)


class CatalogFilterForm(forms.Form):
    """GET filter form matching catalog code or name and usage status."""

    q = forms.CharField(
        label="Từ khóa",
        required=False,
        max_length=MAX_KEYWORD_LENGTH,
        strip=True,
        widget=forms.TextInput(
            attrs={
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
        label="Trạng thái",
        required=False,
        choices=CATALOG_STATUS_FILTER_CHOICES,
        initial="",
        error_messages={
            "invalid_choice": "Trạng thái sử dụng đã chọn không hợp lệ.",
        },
    )

    def __init__(self, *args, spec: CatalogSpec, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["q"].widget.attrs["placeholder"] = (
            f"Nhập mã hoặc tên {spec.label_lower}..."
        )


class CatalogItemForm(forms.Form):
    """Create/update form editing only name (``ten``) and description (``mo_ta``)."""

    ten = forms.CharField(
        label="Tên",
        required=True,
        max_length=MAX_CATALOG_NAME_LENGTH,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "maxlength": str(MAX_CATALOG_NAME_LENGTH),
                "autocomplete": "off",
            }
        ),
    )
    mo_ta = forms.CharField(
        label="Mô tả",
        required=False,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
            }
        ),
    )

    def __init__(
        self,
        *args,
        spec: CatalogSpec,
        instance=None,
        catalog_token: str = "",
        **kwargs,
    ):
        self.spec = spec
        self.instance = instance
        if instance is not None:
            initial = {
                "ten": get_item_name(spec, instance),
                "mo_ta": instance.mo_ta or "",
                "catalog_token": catalog_token,
            }
            initial.update(kwargs.get("initial") or {})
            kwargs["initial"] = initial

        super().__init__(*args, **kwargs)
        if instance is not None:
            self.fields["catalog_token"] = forms.CharField(
                required=False,
                widget=forms.HiddenInput(),
                initial=catalog_token,
            )
        name_field = self.fields["ten"]
        name_field.label = spec.name_label
        name_field.widget.attrs["placeholder"] = f"Nhập {spec.name_label.lower()}..."
        name_field.error_messages = {
            **name_field.error_messages,
            "required": f"Vui lòng nhập {spec.name_label.lower()}.",
            "max_length": (
                f"{spec.name_label} không được vượt quá "
                f"{MAX_CATALOG_NAME_LENGTH} ký tự."
            ),
        }
        self.fields["mo_ta"].widget.attrs["placeholder"] = (
            f"Nhập mô tả {spec.label_lower} (không bắt buộc)..."
        )

    def clean_ten(self) -> str:
        name = self.cleaned_data["ten"]
        if not name:
            raise forms.ValidationError(
                f"Vui lòng nhập {self.spec.name_label.lower()}.",
                code="required",
            )
        exclude_code = self.instance.pk if self.instance is not None else None
        if self.spec.unique_name and is_catalog_name_duplicate(
            self.spec, name, exclude_code=exclude_code
        ):
            raise forms.ValidationError(
                self.spec.duplicate_name_message,
                code="duplicate",
            )
        return name


class CatalogStatusChangeForm(forms.Form):
    """Confirmation form capturing a required reason for discontinue or re-activate."""

    catalog_token = forms.CharField(required=False, widget=forms.HiddenInput())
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
        spec: CatalogSpec,
        catalog_token: str = "",
        **kwargs,
    ):
        if catalog_token:
            initial = {"catalog_token": catalog_token}
            initial.update(kwargs.get("initial") or {})
            kwargs["initial"] = initial
        super().__init__(*args, **kwargs)
        reason_field = self.fields["ly_do"]
        reason_field.label = f"Lý do {action_label_lower}"
        reason_field.widget.attrs["placeholder"] = (
            f"Nhập lý do {action_label_lower} {spec.label_lower} này..."
        )
        reason_field.error_messages = {
            **reason_field.error_messages,
            "required": f"Vui lòng nhập lý do {action_label_lower}.",
            "max_length": (
                f"Lý do {action_label_lower} không được vượt quá "
                f"{MAX_REASON_LENGTH} ký tự."
            ),
        }
