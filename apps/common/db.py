"""Giao dịch ghi an toàn khi nhiều người dùng thao tác đồng thời trên SQLite."""

from contextlib import contextmanager

from django.db import connection, transaction


def giu_khoa_ghi_sqlite(model) -> None:
    """Lấy khóa ghi SQLite ngay đầu transaction, trước mọi câu đọc.

    Django mở transaction SQLite bằng ``BEGIN`` (DEFERRED): câu đọc đầu tiên giữ
    khóa SHARED, câu ghi đầu tiên mới xin nâng lên RESERVED. Nếu hai người cùng
    đọc rồi cùng ghi, SQLite không thể chờ việc nâng khóa (sẽ deadlock) nên trả
    ngay SQLITE_BUSY → ``OperationalError: database is locked``. Một câu UPDATE
    không đổi dòng nào làm câu lệnh đầu tiên khiến transaction xin khóa ghi khi
    chưa giữ khóa đọc nào – lúc này SQLite chờ theo busy timeout (mặc định 5 giây)
    thay vì báo lỗi, giống ``BEGIN IMMEDIATE``. CSDL khác không cần (và bỏ qua)
    bước này; ở đó ``select_for_update`` khóa dòng như thường.

    Chỉ hiệu quả khi đây là câu lệnh đầu tiên của transaction: nếu bên gọi đã đọc
    CSDL trong transaction của mình thì SQLite không cho chờ nâng khóa.

    ``model``: model bất kỳ, chỉ dùng bảng của nó cho câu UPDATE rỗng.
    """
    if connection.vendor != "sqlite":
        return
    bang = connection.ops.quote_name(model._meta.db_table)
    cot = connection.ops.quote_name(model._meta.pk.column)
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {bang} SET {cot} = {cot} WHERE 0 = 1")


@contextmanager
def giao_dich_ghi(model):
    """``transaction.atomic()`` đã giữ khóa ghi; dùng được làm ``with`` hoặc decorator.

    Các giao dịch cùng loại được tuần tự hóa: giao dịch đến sau chờ rồi đọc dữ
    liệu mới nhất, thay vì thất bại ngay.
    """
    with transaction.atomic():
        giu_khoa_ghi_sqlite(model)
        yield
