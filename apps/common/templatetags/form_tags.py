"""Template filters and tags supporting reusable form and pagination components."""

from django import template
from django.http import QueryDict

register = template.Library()


@register.filter
def hidden_field_errors(form) -> list[dict[str, str]]:
    """Return error dicts ``{"label": ..., "message": ...}`` for hidden fields."""
    if not form or not hasattr(form, "hidden_fields"):
        return []

    errors: list[dict[str, str]] = []
    for field in form.hidden_fields():
        label = field.label or field.name
        for message in field.errors:
            errors.append({"label": label, "message": message})
    return errors


def _field_error_target_id(bound_field) -> str:
    """Return the HTML id of the visible, focusable control for ``bound_field``."""
    if bound_field.id_for_label:
        return bound_field.id_for_label
    for subwidget in bound_field.subwidgets:
        if subwidget.id_for_label:
            return subwidget.id_for_label
    if getattr(bound_field.field.widget, "use_fieldset", False):
        return ""
    return bound_field.auto_id or ""


@register.simple_tag
def should_show_error_summary(form, method: str = "post", show_error_summary=None) -> bool:
    """Return True when ``components/form.html`` should render the full error summary."""
    if (method or "post").lower() == "get":
        return False
    if show_error_summary not in (None, ""):
        return bool(show_error_summary)
    return bool(getattr(form, "show_error_summary", True))


@register.simple_tag
def build_error_summary(form=None, formset=None, extra_errors=None) -> dict | None:
    """Collect general and field errors from a form and optional formset.

    Returns ``None`` when there are no errors to display.
    """
    general_errors: list[str] = []
    seen_general: set[str] = set()
    field_errors: list[dict[str, str]] = []
    invalid_field_count = 0

    def _add_general(text: str) -> None:
        msg = str(text).strip()
        if msg and msg not in seen_general:
            seen_general.add(msg)
            general_errors.append(msg)

    def _collect_form(target_form, *, line_number: int | None = None) -> None:
        nonlocal invalid_field_count
        if not target_form:
            return
        if hasattr(target_form, "non_field_errors"):
            for err in target_form.non_field_errors():
                prefix = f"Dòng {line_number}: " if line_number is not None else ""
                _add_general(f"{prefix}{err}")
        if hasattr(target_form, "hidden_fields"):
            for hidden_field in target_form.hidden_fields():
                label = hidden_field.label or hidden_field.name
                for err in hidden_field.errors:
                    prefix = (
                        f"Dòng {line_number} – " if line_number is not None else ""
                    )
                    _add_general(f"{prefix}{label}: {err}")
        if hasattr(target_form, "visible_fields"):
            for bf in target_form.visible_fields():
                if not bf.errors:
                    continue
                invalid_field_count += 1
                base_label = str(bf.label or bf.name)
                label = (
                    f"Dòng {line_number} – {base_label}"
                    if line_number is not None
                    else base_label
                )
                target_id = _field_error_target_id(bf)
                field_key = target_id or f"{bf.html_name}:{line_number or 0}"
                for err in bf.errors:
                    field_errors.append(
                        {
                            "target_id": target_id,
                            "field_key": field_key,
                            "base_label": base_label,
                            "label": label,
                            "message": str(err),
                        }
                    )

    _collect_form(form)

    if formset is not None:
        if hasattr(formset, "non_form_errors"):
            for err in formset.non_form_errors():
                _add_general(str(err))
        for idx, line_form in enumerate(getattr(formset, "forms", ()), start=1):
            _collect_form(line_form, line_number=idx)

    if extra_errors:
        for entry in extra_errors:
            if isinstance(entry, dict):
                _add_general(entry.get("message", ""))
            else:
                _add_general(str(entry))

    if not general_errors and not field_errors:
        return None

    if invalid_field_count > 0:
        heading = f"Vui lòng kiểm tra {invalid_field_count} mục bên dưới"
    else:
        heading = "Vui lòng kiểm tra lại thông tin"

    return {
        "field_count": invalid_field_count,
        "heading": heading,
        "general_errors": general_errors,
        "field_errors": field_errors,
    }


@register.simple_tag
def build_pagination(
    page_obj,
    query_string: str = "",
    page_items=None,
    prev_page_url: str | None = None,
    next_page_url: str | None = None,
) -> dict | None:
    """Build normalized pagination data for ``components/pagination.html``.

    Returns ``None`` when there is only one page (or no ``page_obj``) so the
    template renders nothing.
    """
    if not page_obj or not page_obj.has_other_pages():
        return None

    if page_items:
        return {
            "prev_url": prev_page_url,
            "next_url": next_page_url,
            "items": list(page_items),
        }

    def _page_url(page_number: int) -> str:
        params = QueryDict(query_string or "", mutable=True)
        params["page"] = str(page_number)
        return f"?{params.urlencode()}"

    prev_url = (
        _page_url(page_obj.previous_page_number()) if page_obj.has_previous() else None
    )
    next_url = (
        _page_url(page_obj.next_page_number()) if page_obj.has_next() else None
    )
    ellipsis = page_obj.paginator.ELLIPSIS
    items: list[dict] = []
    for entry in page_obj.paginator.get_elided_page_range(
        page_obj.number, on_each_side=2, on_ends=1
    ):
        if entry == ellipsis:
            items.append({"is_ellipsis": True, "label": str(ellipsis)})
        else:
            page_num = int(entry)
            items.append(
                {
                    "is_ellipsis": False,
                    "number": page_num,
                    "label": str(page_num),
                    "url": _page_url(page_num),
                    "is_current": page_num == page_obj.number,
                }
            )

    return {
        "prev_url": prev_url,
        "next_url": next_url,
        "items": items,
    }


_STATUS_BADGE_CLASS_BY_VARIANT: dict[str, str] = {
    "success": "badge--success",
    "warning": "badge--warning",
    "danger": "badge--danger",
    "neutral": "badge--neutral",
}
_VALID_STATUS_BADGE_CLASSES: frozenset[str] = frozenset(
    _STATUS_BADGE_CLASS_BY_VARIANT.values()
)


@register.simple_tag
def resolve_status_badge_class(
    variant: str = "",
    badge_class: str = "",
    is_active=None,
    is_inactive=None,
) -> str:
    """Resolve the semantic CSS modifier class for ``components/status_badge.html``."""
    clean_variant = str(variant or "").strip().lower()
    if clean_variant in _STATUS_BADGE_CLASS_BY_VARIANT:
        return _STATUS_BADGE_CLASS_BY_VARIANT[clean_variant]

    clean_class = str(badge_class or "").strip()
    if clean_class in _VALID_STATUS_BADGE_CLASSES:
        return clean_class

    if is_active not in (None, ""):
        return "badge--success" if bool(is_active) else "badge--neutral"

    if is_inactive not in (None, ""):
        return "badge--neutral" if bool(is_inactive) else "badge--success"

    return "badge--neutral"
