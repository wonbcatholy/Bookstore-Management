"""Tìm kiếm chữ tiếng Việt dùng chung cho các trang danh sách."""

from apps.books.search import normalize_search_text


def khoa_khop_tu_khoa(queryset, tu_khoa: str, *truong: str) -> list:
    """Khóa chính các bản ghi có một trong ``truong`` chứa ``tu_khoa``.

    Không phân biệt hoa/thường và dấu, giống tra cứu sách (CN06). So khớp trong
    Python vì ``icontains`` trên SQLite chỉ bỏ qua hoa/thường với chữ ASCII.
    """
    can_tim = normalize_search_text(tu_khoa)
    if not can_tim:
        return []
    return [
        khoa
        for khoa, *gia_tri in queryset.values_list("pk", *truong).iterator()
        if any(can_tim in normalize_search_text(v) for v in gia_tri if v)
    ]
