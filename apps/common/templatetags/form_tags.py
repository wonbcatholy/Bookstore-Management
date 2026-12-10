"""Template filters supporting reusable form components."""

from django import template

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
