"""Nghiệp vụ khách hàng và điểm thân thiết (CN12–CN13).

Điểm chỉ thay đổi qua ``ghi_nhan_diem`` (hoặc các hàm bọc bên dưới):
- Ghi ``LichSuDiem`` và cập nhật ``KhachHang.diem_hien_tai`` trong cùng một
  transaction, khóa dòng khách hàng → không giữ kết quả một phần (AF-08).
- Chống trùng bằng ``ma_khoa_chong_trung`` (UNIQUE): gọi lại với cùng khóa thì
  bỏ qua và trả về bản ghi cũ (AF-05).

Tỷ lệ quy đổi điểm do Admin cấu hình ở CN19 (``apps.store_config``): nơi gọi truyền vào
``so_tien_moi_diem``. Hướng dẫn tích hợp: ``docs/S7_Huong_dan_tich_hop_ton_kho_diem.md``.
"""

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError

from .models import (
    KhachHang,
    LichSuDiem,
    LoaiPhatSinhDiem,
    NguonPhatSinhDiem,
    TrangThaiKhachHang,
)


class DiemError(Exception):
    """Lỗi nghiệp vụ điểm/khách hàng; ``message`` là thông báo tiếng Việt."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class KhachHangKhongHopLeError(DiemError):
    """AF-02 (CN13) / AF-04: khách hàng không tồn tại hoặc ngừng hoạt động."""


class DiemKhongHopLeError(DiemError):
    """Dữ liệu điểm không hợp lệ hoặc số điểm sau xử lý âm."""


class TrangThaiKhongPhuHopError(DiemError):
    """CN12 AF-07: thao tác không phù hợp với trạng thái hiện tại."""


class KhongTheXoaKhachHangError(DiemError):
    """CN12 AF-06: hồ sơ đã có giao dịch hoặc dữ liệu tham chiếu."""


@dataclass(frozen=True)
class KetQuaGhiDiem:
    lich_su: LichSuDiem
    #: False khi yêu cầu bị bỏ qua vì đã xử lý trước đó (trùng khóa).
    da_ghi_moi: bool


def tinh_diem(gia_tri_thanh_toan: int, so_tien_moi_diem: int, toi_da_moi_don: int | None = None) -> int:
    """Điểm = giá trị thanh toán thực tế // số tiền mỗi điểm, làm tròn xuống (CN13 BF-02).

    ``gia_tri_thanh_toan``: sau chiết khấu, chưa gồm phí vận chuyển (VNĐ).
    ``toi_da_moi_don``: giới hạn điểm mỗi đơn nếu CN19 có cấu hình.
    """
    if so_tien_moi_diem <= 0:
        raise DiemKhongHopLeError("Tỷ lệ quy đổi điểm phải lớn hơn 0.")
    if gia_tri_thanh_toan < 0:
        raise DiemKhongHopLeError("Giá trị thanh toán không được âm.")
    diem = gia_tri_thanh_toan // so_tien_moi_diem
    if toi_da_moi_don is not None:
        diem = min(diem, toi_da_moi_don)
    return diem


def ghi_nhan_diem(
    *,
    ma_khach_hang: str,
    so_diem_thay_doi: int,
    loai_phat_sinh: str,
    nguon_phat_sinh: str,
    ma_nguon_phat_sinh: str,
    ma_khoa_chong_trung: str,
    tham_so_diem_ap_dung: int,
    nguoi_thuc_hien=None,
    ly_do: str | None = None,
) -> KetQuaGhiDiem:
    """Ghi một phát sinh điểm và cập nhật số dư một cách nguyên tử, chống trùng."""
    if loai_phat_sinh not in LoaiPhatSinhDiem.values:
        raise DiemKhongHopLeError("Loại phát sinh điểm không hợp lệ.")
    if not isinstance(so_diem_thay_doi, int) or isinstance(so_diem_thay_doi, bool) or so_diem_thay_doi == 0:
        raise DiemKhongHopLeError("Số điểm thay đổi phải là số nguyên khác 0.")
    if loai_phat_sinh == LoaiPhatSinhDiem.CONG and so_diem_thay_doi < 0:
        raise DiemKhongHopLeError("Phát sinh cộng điểm phải có số điểm dương.")
    if loai_phat_sinh == LoaiPhatSinhDiem.TRU and so_diem_thay_doi > 0:
        raise DiemKhongHopLeError("Phát sinh trừ điểm phải có số điểm âm.")
    if not ma_khoa_chong_trung or not ma_nguon_phat_sinh:
        raise DiemKhongHopLeError("Thiếu giao dịch nguồn hoặc khóa chống trùng của phát sinh điểm.")

    da_co = LichSuDiem.objects.filter(ma_khoa_chong_trung=ma_khoa_chong_trung).first()
    if da_co:
        return KetQuaGhiDiem(da_co, False)

    try:
        with transaction.atomic():
            try:
                khach = KhachHang.objects.select_for_update().get(pk=ma_khach_hang)
            except KhachHang.DoesNotExist:
                raise KhachHangKhongHopLeError(f"Không tìm thấy khách hàng {ma_khach_hang}.") from None

            if loai_phat_sinh == LoaiPhatSinhDiem.CONG and not khach.dang_hoat_dong:
                raise KhachHangKhongHopLeError(
                    f"Khách hàng {khach.ma_khach_hang} đã ngừng hoạt động; không cộng điểm mới."
                )

            diem_truoc = khach.diem_hien_tai
            diem_sau = diem_truoc + so_diem_thay_doi
            if diem_sau < 0:
                raise DiemKhongHopLeError(
                    f"Số điểm sau xử lý của khách hàng {khach.ma_khach_hang} sẽ âm "
                    f"({diem_truoc} → {diem_sau}); không áp dụng."
                )

            lich_su = LichSuDiem.objects.create(
                khach_hang=khach,
                so_diem_thay_doi=so_diem_thay_doi,
                loai_phat_sinh=loai_phat_sinh,
                nguon_phat_sinh=nguon_phat_sinh,
                ma_nguon_phat_sinh=ma_nguon_phat_sinh,
                diem_truoc=diem_truoc,
                diem_sau=diem_sau,
                ma_khoa_chong_trung=ma_khoa_chong_trung,
                tham_so_diem_ap_dung=tham_so_diem_ap_dung,
                tai_khoan=nguoi_thuc_hien,
                ly_do=ly_do,
            )
            KhachHang.objects.filter(pk=khach.pk).update(diem_hien_tai=diem_sau)
            return KetQuaGhiDiem(lich_su, True)
    except IntegrityError:
        # Hai yêu cầu cùng khóa chạy song song: yêu cầu thua sẽ đọc bản ghi đã có.
        da_co = LichSuDiem.objects.filter(ma_khoa_chong_trung=ma_khoa_chong_trung).first()
        if da_co:
            return KetQuaGhiDiem(da_co, False)
        raise


def cong_diem_ban_hang(
    *,
    ma_khach_hang: str,
    ma_hoa_don: str,
    gia_tri_thanh_toan: int,
    so_tien_moi_diem: int,
    toi_da_moi_don: int | None = None,
    nguoi_thuc_hien=None,
) -> KetQuaGhiDiem | None:
    """Cộng điểm cho hóa đơn đã hoàn tất (CN13 BF-02). Mỗi hóa đơn cộng tối đa một lần.

    Trả về ``None`` nếu số điểm tính được bằng 0 (không tạo phát sinh rỗng).
    Gọi trong cùng transaction với bước ghi nhận thanh toán (CN16).
    """
    diem = tinh_diem(gia_tri_thanh_toan, so_tien_moi_diem, toi_da_moi_don)
    if diem == 0:
        return None
    return ghi_nhan_diem(
        ma_khach_hang=ma_khach_hang,
        so_diem_thay_doi=diem,
        loai_phat_sinh=LoaiPhatSinhDiem.CONG,
        nguon_phat_sinh=NguonPhatSinhDiem.HOA_DON,
        ma_nguon_phat_sinh=ma_hoa_don,
        ma_khoa_chong_trung=f"CONG:HD:{ma_hoa_don}",
        tham_so_diem_ap_dung=so_tien_moi_diem,
        nguoi_thuc_hien=nguoi_thuc_hien,
    )


def tru_diem_huy_hoan_tra(
    *,
    ma_khach_hang: str,
    ma_yeu_cau: str,
    so_diem_tru: int,
    tham_so_diem_ap_dung: int,
    nguoi_thuc_hien=None,
    ly_do: str | None = None,
) -> KetQuaGhiDiem:
    """Trừ điểm khi yêu cầu hủy/hoàn trả có hiệu lực (CN13 BF-03). Một lần cho mỗi yêu cầu.

    ``so_diem_tru`` > 0 do CN17 tính (hủy toàn bộ: toàn bộ điểm đã cộng;
    hoàn trả một phần: theo tỷ lệ giá trị hoàn trả).
    Khách ngừng hoạt động vẫn bị trừ (chỉ chặn cộng điểm mới).
    """
    if so_diem_tru <= 0:
        raise DiemKhongHopLeError("Số điểm trừ phải lớn hơn 0.")
    return ghi_nhan_diem(
        ma_khach_hang=ma_khach_hang,
        so_diem_thay_doi=-so_diem_tru,
        loai_phat_sinh=LoaiPhatSinhDiem.TRU,
        nguon_phat_sinh=NguonPhatSinhDiem.HUY_HOAN_TRA,
        ma_nguon_phat_sinh=ma_yeu_cau,
        ma_khoa_chong_trung=f"TRU:YC:{ma_yeu_cau}",
        tham_so_diem_ap_dung=tham_so_diem_ap_dung,
        nguoi_thuc_hien=nguoi_thuc_hien,
        ly_do=ly_do,
    )


# ---------------------------------------------------------------------------
# Quản lý trạng thái hồ sơ (CN12 BF-05, BF-06) – chỉ Admin
# ---------------------------------------------------------------------------


@transaction.atomic
def ngung_hoat_dong_khach_hang(ma_khach_hang: str, ly_do: str) -> KhachHang:
    """Chuyển hồ sơ sang ngừng hoạt động, giữ nguyên lịch sử và điểm (BF-05)."""
    ly_do = " ".join((ly_do or "").split())
    if not ly_do:
        raise DiemKhongHopLeError("Vui lòng nhập lý do ngừng hoạt động.")
    khach = KhachHang.objects.select_for_update().get(pk=ma_khach_hang)
    if not khach.dang_hoat_dong:
        raise TrangThaiKhongPhuHopError("Hồ sơ khách hàng đã ở trạng thái ngừng hoạt động.")
    khach.trang_thai = TrangThaiKhachHang.NGUNG_HOAT_DONG
    khach.ly_do_ngung_hoat_dong = ly_do[:255]
    khach.save(update_fields=["trang_thai", "ly_do_ngung_hoat_dong"])
    return khach


@transaction.atomic
def kich_hoat_lai_khach_hang(ma_khach_hang: str) -> KhachHang:
    """Kích hoạt lại hồ sơ đã ngừng hoạt động (CN12 BF-01: gợi ý kích hoạt lại thay vì tạo mới)."""
    khach = KhachHang.objects.select_for_update().get(pk=ma_khach_hang)
    if khach.dang_hoat_dong:
        raise TrangThaiKhongPhuHopError("Hồ sơ khách hàng đang hoạt động.")
    khach.trang_thai = TrangThaiKhachHang.DANG_HOAT_DONG
    khach.ly_do_ngung_hoat_dong = None
    khach.save(update_fields=["trang_thai", "ly_do_ngung_hoat_dong"])
    return khach


def xoa_khach_hang(ma_khach_hang: str) -> None:
    """Xóa hồ sơ chưa có giao dịch/tham chiếu (BF-06).

    Hồ sơ có dữ liệu tham chiếu (lịch sử điểm, sau này là hóa đơn, giỏ hàng – các
    FK đều PROTECT) thì từ chối (AF-06) và KHÔNG tự chuyển sang ngừng hoạt động.
    """
    khach = KhachHang.objects.get(pk=ma_khach_hang)
    try:
        with transaction.atomic():
            khach.delete()
    except ProtectedError:
        raise KhongTheXoaKhachHangError(
            "Không thể xóa: hồ sơ đã được sử dụng trong nghiệp vụ (có lịch sử giao dịch hoặc điểm). "
            "Hãy dùng thao tác Ngừng hoạt động nếu cần."
        ) from None
