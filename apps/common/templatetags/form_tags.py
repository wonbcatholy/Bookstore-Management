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
