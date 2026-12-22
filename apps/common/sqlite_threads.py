"""Hỗ trợ kiểm thử đồng thời bằng luồng thật trên SQLite dạng file.

CSDL test mặc định là SQLite in-memory dùng chung cache – cơ chế khóa khác file
thật – nên dữ liệu được sao (backup API) sang một file tạm; mỗi luồng mở kết nối
riêng tới file đó. Dùng cùng ``TransactionTestCase``.
"""

import os
import shutil
import sqlite3
import tempfile
import threading

from django.db import connection, connections


class SQLiteNhieuLuongMixin:
    """``chuyen_sang_file()`` sau khi tạo dữ liệu, rồi ``chay_song_song`` / ``tren_file``."""

    # Khôi phục dữ liệu từ data migration (nhóm quyền, ...) sau khi flush.
    serialized_rollback = True

    def chuyen_sang_file(self):
        thu_muc = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, thu_muc, ignore_errors=True)
        duong_dan = os.path.join(thu_muc, "dong_thoi.sqlite3")
        connection.ensure_connection()
        dich = sqlite3.connect(duong_dan)
        try:
            connection.connection.backup(dich)
        finally:
            dich.close()
        self.lop_ket_noi = type(connections["default"])
        self.cau_hinh = {**connections["default"].settings_dict, "NAME": duong_dan}

    def chay_song_song(self, cong_viec):
        """Chạy đồng thời, mỗi hàm một luồng/kết nối. Trả về kết quả hoặc exception của từng hàm."""
        rao = threading.Barrier(len(cong_viec))
        ket_qua = [None] * len(cong_viec)

        def chay(i, ham):
            connections["default"] = self.lop_ket_noi(dict(self.cau_hinh), "default")
            try:
                connections["default"].ensure_connection()
                rao.wait(timeout=30)
                ket_qua[i] = ham()
            except Exception as error:  # noqa: BLE001 – ghi lại để kiểm tra ở luồng chính
                ket_qua[i] = error
            finally:
                connections.close_all()
                del connections["default"]

        luong = [threading.Thread(target=chay, args=(i, ham)) for i, ham in enumerate(cong_viec)]
        for t in luong:
            t.start()
        for t in luong:
            t.join(timeout=60)
        self.assertFalse(any(t.is_alive() for t in luong), "Luồng kiểm thử đồng thời bị treo")
        return ket_qua

    def tren_file(self, ham):
        """Đọc/ghi CSDL file bằng một kết nối riêng (để kiểm tra trạng thái sau khi chạy)."""
        ket_qua = self.chay_song_song([ham])[0]
        if isinstance(ket_qua, Exception):
            raise ket_qua
        return ket_qua
