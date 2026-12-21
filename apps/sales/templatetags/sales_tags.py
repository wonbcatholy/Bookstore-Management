"""Template filters cho hóa đơn: định dạng tiền VNĐ dùng chung với tra cứu sách."""

from django import template

from apps.books.search import format_vnd

register = template.Library()


@register.filter
def vnd(amount):
    if amount in (None, ""):
        return "—"
    return format_vnd(int(amount))
