"""Nghiệp vụ cập nhật tồn kho (CN11).

Mọi thay đổi số lượng tồn phải đi qua module này; không ghi trực tiếp vào
``TonKho.so_luong_ton``. Các hàm đều chạy trong ``transaction.atomic`` và khóa
dòng tồn kho (``select_for_update``) nên khi lỗi ở bất kỳ dòng nào thì không
giữ kết quả cập nhật một phần (BF-02, BF-04, AF-07).

Hướng dẫn tích hợp cho CN10 (xác nhận phiếu nhập) và CN16 (thanh toán):
xem ``docs/S7_Huong_dan_tich_hop_ton_kho_diem.md``.
"""

from collections import OrderedDict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from django.db import transaction

from apps.books.models import Sach

from .models import TonKho

# Giá trị trạng thái phiếu nhập theo ERD v0.2 mục 4 (phieu_nhap.trang_thai).
TRANG_THAI_PHIEU_DA_XAC_NHAN = "DA_XAC_NHAN"


class TonKhoError(Exception):
    """Lỗi nghiệp vụ tồn kho; ``message`` là thông báo tiếng Việt cho người dùng."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class SoLuongKhongHopLeError(TonKhoError):
    """AF-03: số lượng nhập/bán nhỏ hơn hoặc bằng 0."""


class SachKhongHopLeError(TonKhoError):
    """AF-02: sách không tồn tại."""


class KhongDuTonError(TonKhoError):
    """AF-04: số lượng bán vượt tồn hiện tại."""

    def __init__(self, message: str, thieu: dict[str, tuple[int, int]]):
        super().__init__(message)
        #: ``{ma_sach: (so_luong_yeu_cau, so_luong_ton)}``
        self.thieu = thieu


class PhieuChuaXacNhanError(TonKhoError):
    """AF-05: phiếu nhập chưa xác nhận thì không tăng tồn."""


class DaApDungTonKhoError(TonKhoError):
    """AF-06: phiếu đã được cộng tồn, không cộng lần thứ hai."""


@dataclass(frozen=True)
class KetQuaCapNhatTon:
    ma_sach: str
    ton_truoc: int
    ton_sau: int


def _gop_so_luong(dong_hang: Mapping[str, int] | Iterable[tuple[str, int]]) -> "OrderedDict[str, int]":
    """Gộp các dòng cùng sách và kiểm tra số lượng > 0 (AF-03)."""
    items = dong_hang.items() if isinstance(dong_hang, Mapping) else dong_hang
    tong: OrderedDict[str, int] = OrderedDict()
    for ma_sach, so_luong in items:
        if isinstance(so_luong, bool) or not isinstance(so_luong, int) or so_luong <= 0:
            raise SoLuongKhongHopLeError(
                f"Số lượng của sách {ma_sach} không hợp lệ: phải là số nguyên lớn hơn 0."
            )
        ma_sach = str(ma_sach)
        tong[ma_sach] = tong.get(ma_sach, 0) + so_luong
    if not tong:
        raise SoLuongKhongHopLeError("Giao dịch không có dòng sách nào để cập nhật tồn.")
    return tong


def _khoa_ton_kho(ma_sach_list: list[str]) -> dict[str, TonKho]:
    """Khóa (theo thứ tự mã để tránh deadlock) và trả về dòng tồn kho của các sách."""
    ma_sach_sorted = sorted(set(ma_sach_list))
    ton_kho = {
        tk.sach_id: tk
        for tk in TonKho.objects.select_for_update().filter(sach_id__in=ma_sach_sorted).order_by("sach_id")
    }
    thieu_ban_ghi = [ma for ma in ma_sach_sorted if ma not in ton_kho]
    if thieu_ban_ghi:
        sach_ton_tai = set(Sach.objects.filter(ma_sach__in=thieu_ban_ghi).values_list("ma_sach", flat=True))
        khong_ton_tai = [ma for ma in thieu_ban_ghi if ma not in sach_ton_tai]
        if khong_ton_tai:
            raise SachKhongHopLeError(
                "Không tìm thấy sách: " + ", ".join(khong_ton_tai) + ". Không cập nhật tồn cho giao dịch này."
            )
        # Sách có nhưng thiếu dòng tồn kho (dữ liệu cũ): tạo dòng 0 rồi khóa lại.
        for ma in thieu_ban_ghi:
            TonKho.objects.get_or_create(sach_id=ma)
        for tk in TonKho.objects.select_for_update().filter(sach_id__in=thieu_ban_ghi).order_by("sach_id"):
            ton_kho[tk.sach_id] = tk
    return ton_kho


def lay_so_luong_ton(ma_sach: str) -> int:
    """Số lượng tồn hiện tại của một sách (BF-01). Sách không tồn tại -> ``SachKhongHopLeError``."""
    try:
        return TonKho.objects.get(sach_id=ma_sach).so_luong_ton
    except TonKho.DoesNotExist:
        if Sach.objects.filter(ma_sach=ma_sach).exists():
            return 0
        raise SachKhongHopLeError(f"Không tìm thấy sách {ma_sach}.")


def kiem_tra_du_ton(dong_hang: Mapping[str, int] | Iterable[tuple[str, int]]) -> None:
    """BF-03: kiểm tra đủ tồn trước khi bán, không thay đổi dữ liệu.

    Raise ``KhongDuTonError`` liệt kê các sách thiếu (AF-04).
    """
    tong = _gop_so_luong(dong_hang)
    ton_hien_tai = dict(TonKho.objects.filter(sach_id__in=tong).values_list("sach_id", "so_luong_ton"))
    khong_ton_tai = [
        ma for ma in tong if ma not in ton_hien_tai and not Sach.objects.filter(ma_sach=ma).exists()
    ]
    if khong_ton_tai:
        raise SachKhongHopLeError("Không tìm thấy sách: " + ", ".join(khong_ton_tai) + ".")
    _bao_loi_neu_thieu(tong, {ma: ton_hien_tai.get(ma, 0) for ma in tong})


def _bao_loi_neu_thieu(tong: Mapping[str, int], ton: Mapping[str, int]) -> None:
    thieu = {ma: (sl, ton[ma]) for ma, sl in tong.items() if sl > ton[ma]}
    if thieu:
        chi_tiet = "; ".join(f"{ma}: yêu cầu {sl}, còn {con}" for ma, (sl, con) in thieu.items())
        raise KhongDuTonError(f"Không đủ tồn kho ({chi_tiet}). Vui lòng điều chỉnh số lượng.", thieu)


@transaction.atomic
def cong_ton_kho(dong_hang: Mapping[str, int] | Iterable[tuple[str, int]]) -> list[KetQuaCapNhatTon]:
    """Tăng tồn: Tồn sau = Tồn trước + Số lượng (BF-02 bước 4).

    Hàm cấp thấp – KHÔNG tự chống lặp. Nghiệp vụ nhập kho nên dùng ``ap_dung_phieu_nhap``.
    """
    tong = _gop_so_luong(dong_hang)
    ton_kho = _khoa_ton_kho(list(tong))
    ket_qua = []
    for ma_sach, so_luong in tong.items():
        tk = ton_kho[ma_sach]
        truoc = tk.so_luong_ton
        tk.so_luong_ton = truoc + so_luong
        tk.save(update_fields=["so_luong_ton"])
        ket_qua.append(KetQuaCapNhatTon(ma_sach, truoc, tk.so_luong_ton))
    return ket_qua


@transaction.atomic
def tru_ton_kho(dong_hang: Mapping[str, int] | Iterable[tuple[str, int]]) -> list[KetQuaCapNhatTon]:
    """Giảm tồn: Tồn sau = Tồn trước − Số lượng bán (BF-04 bước 3).

    Kiểm tra lại đủ tồn sau khi đã khóa dòng (AF-04: tồn có thể đã thay đổi).
    Hàm cấp thấp – nghiệp vụ thanh toán (CN16) phải tự chống giảm tồn lặp cho cùng hóa đơn.
    """
    tong = _gop_so_luong(dong_hang)
    ton_kho = _khoa_ton_kho(list(tong))
    _bao_loi_neu_thieu(tong, {ma: ton_kho[ma].so_luong_ton for ma in tong})
    ket_qua = []
    for ma_sach, so_luong in tong.items():
        tk = ton_kho[ma_sach]
        truoc = tk.so_luong_ton
        tk.so_luong_ton = truoc - so_luong
        tk.save(update_fields=["so_luong_ton"])
        ket_qua.append(KetQuaCapNhatTon(ma_sach, truoc, tk.so_luong_ton))
    return ket_qua


@transaction.atomic
def ap_dung_phieu_nhap(phieu, dong_nhap: Mapping[str, int] | Iterable[tuple[str, int]]) -> list[KetQuaCapNhatTon]:
    """Cộng tồn từ một phiếu nhập đã xác nhận, đúng một lần (BF-02, AF-05, AF-06).

    ``phieu`` là bản ghi ``PhieuNhap`` (CN10) có các thuộc tính theo ERD:
    ``trang_thai`` và ``da_ap_dung_ton_kho``. Nơi gọi nên lấy phiếu bằng
    ``select_for_update()`` trong cùng transaction với bước xác nhận phiếu.

    ``dong_nhap``: ``{ma_sach: so_luong}`` hoặc danh sách ``(ma_sach, so_luong)``
    lấy từ các dòng chi tiết phiếu.

    Thành công: cộng tồn từng sách, đặt ``phieu.da_ap_dung_ton_kho = True`` và lưu.
    Lỗi ở bất kỳ dòng nào: raise ``TonKhoError``, không giữ thay đổi nào.
    """
    if getattr(phieu, "trang_thai", None) != TRANG_THAI_PHIEU_DA_XAC_NHAN:
        raise PhieuChuaXacNhanError("Phiếu nhập chưa được xác nhận nên chưa cập nhật tồn kho.")
    if getattr(phieu, "da_ap_dung_ton_kho", False):
        raise DaApDungTonKhoError("Phiếu nhập đã được cập nhật vào kho trước đó; không cộng tồn lần thứ hai.")

    ket_qua = cong_ton_kho(dong_nhap)
    phieu.da_ap_dung_ton_kho = True
    phieu.save(update_fields=["da_ap_dung_ton_kho"])
    return ket_qua
