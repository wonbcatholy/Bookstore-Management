"""Nghiệp vụ hóa đơn (CN14) và thanh toán (CN16) tích hợp tồn kho (CN11), điểm (CN13).

- ``lap_hoa_don``: kiểm tra lại sách, số lượng, tồn, khách hàng; lưu hóa đơn và
  toàn bộ dòng trong một transaction; chống lập trùng theo ``ma_gio_hang``;
  an toàn khi nhiều thu ngân lập hóa đơn đồng thời trên SQLite.
  Chưa giảm tồn (CN14 BF-01).
- ``ghi_nhan_thanh_toan``: khóa hóa đơn, kiểm tra số tiền, tạo ``ThanhToan``,
  chuyển PAID, trừ tồn và cộng điểm **trong cùng một transaction**; bất kỳ bước
  nào lỗi thì hoàn tác toàn bộ (CN16 AF-07, AF-08; CN13 AF-08). Gọi lại cho hóa
  đơn đã PAID bị từ chối, không trừ tồn/cộng điểm lần hai (CN16 AF-03).

Mọi lỗi nghiệp vụ kế thừa ``HoaDonError`` và có ``.message`` tiếng Việt.
Hướng dẫn tích hợp: ``docs/S8_Huong_dan_hoa_don_thanh_toan.md``.
"""

import time
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass

from django.db import IntegrityError, OperationalError, connection, transaction
from django.utils import timezone

from apps.books.models import Sach, TrangThaiKinhDoanh
from apps.books.search import format_vnd
from apps.common.models import record_audit_log
from apps.customers import services as diem_services
from apps.customers.models import KhachHang, LichSuDiem
from apps.inventory import services as ton_kho

from .models import (
    ChiTietHoaDon,
    HoaDon,
    PhuongThucThanhToan,
    ThanhToan,
    TrangThaiChungTu,
    TrangThaiThanhToan,
)

#: Số lần thử sinh mã trong cùng một transaction khi mã vừa sinh bị trùng (IntegrityError).
SO_LAN_THU_SINH_MA = 5
#: Số lần chạy lại toàn bộ transaction lập hóa đơn khi CSDL tạm thời bị khóa.
SO_LAN_THU_LAP_HOA_DON = 5
#: Thời gian chờ (giây) trước lần thử lại thứ ``n`` là ``n * THOI_GIAN_CHO_THU_LAI``.
THOI_GIAN_CHO_THU_LAI = 0.05

# Mã lỗi SQLite (byte thấp của extended error code) cho CSDL/bảng đang bị khóa.
_SQLITE_BUSY = 5
_SQLITE_LOCKED = 6


class HoaDonError(Exception):
    """Lỗi nghiệp vụ hóa đơn/thanh toán; ``message`` là thông báo tiếng Việt."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class GiaoDichKhongHopLeError(HoaDonError):
    """CN14 AF-02/AF-03/AF-05: giỏ rỗng, số lượng, sách hoặc khách hàng không hợp lệ."""

    def __init__(self, message: str, loi: list[str] | None = None):
        super().__init__(message)
        self.loi = loi or [message]


class HoaDonDaTonTaiError(HoaDonError):
    """CN14 AF-06: giao dịch đã có hóa đơn; ``hoa_don`` là hóa đơn đã có."""

    def __init__(self, hoa_don: HoaDon):
        super().__init__(f"Giao dịch này đã có hóa đơn {hoa_don.ma_hoa_don}; không tạo thêm hóa đơn trùng.")
        self.hoa_don = hoa_don


class HoaDonKhongTonTaiError(HoaDonError):
    """CN14 AF-07 / CN16 AF-02."""


class HeThongDangBanError(HoaDonError):
    """Không lập được hóa đơn sau số lần thử giới hạn vì CSDL bận/khóa hoặc mã liên tục trùng.

    Không có dữ liệu nào được lưu; người dùng có thể thử lại. ``__cause__`` là lỗi CSDL gốc.
    """

    def __init__(self, message: str = "Hệ thống đang bận nên chưa lập được hóa đơn. Vui lòng thử lại."):
        super().__init__(message)


class HoaDonDaThanhToanError(HoaDonError):
    """CN16 AF-03: hóa đơn đã PAID."""


class TrangThaiHoaDonKhongHopLeError(HoaDonError):
    """CN16 AF-07: hóa đơn không còn ở trạng thái được phép thanh toán."""


class SoTienKhongHopLeError(HoaDonError):
    """CN16 AF-04/AF-05/AF-06: thiếu thông tin, sai số tiền, trả thiếu/thừa."""

    def __init__(self, message: str, con_thieu: int = 0, field: str = "so_tien_khach_tra"):
        super().__init__(message)
        self.con_thieu = con_thieu
        #: Tên trường trên biểu mẫu thanh toán gắn với lỗi.
        self.field = field


@dataclass(frozen=True)
class DongHoaDon:
    """Một dòng giao dịch chuyển từ giỏ hàng sang lập hóa đơn.

    ``don_gia``: giá người lập đã chọn (giá cũ trong giỏ hoặc giá hiện hành, CN14 AF-04).
    """

    ma_sach: str
    so_luong: int
    don_gia: int


@dataclass(frozen=True)
class ThayDoiGia:
    ma_sach: str
    ten_sach: str
    gia_cu: int
    gia_moi: int


@dataclass(frozen=True)
class KetQuaThanhToan:
    hoa_don: HoaDon
    thanh_toan: ThanhToan
    tien_tra_lai: int
    #: Kết quả cộng điểm; ``None`` khi khách lẻ, không có tham số điểm, 0 điểm
    #: hoặc khách đã ngừng hoạt động (xem ``ghi_chu_diem``).
    ket_qua_diem: diem_services.KetQuaGhiDiem | None
    ghi_chu_diem: str = ""


def _la_so_nguyen(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _gop_dong(dong_hang: Iterable[DongHoaDon]) -> "OrderedDict[str, DongHoaDon]":
    """Gộp dòng trùng sách; dòng trùng phải cùng đơn giá."""
    gop: OrderedDict[str, DongHoaDon] = OrderedDict()
    for dong in dong_hang:
        if not isinstance(dong, DongHoaDon):
            dong = DongHoaDon(*dong)
        ma_sach = str(dong.ma_sach or "").strip()
        if not _la_so_nguyen(dong.so_luong) or dong.so_luong <= 0:
            raise GiaoDichKhongHopLeError(
                f"Số lượng của sách {ma_sach or '?'} phải là số nguyên lớn hơn 0. Vui lòng điều chỉnh dòng này."
            )
        if not _la_so_nguyen(dong.don_gia) or dong.don_gia <= 0:
            raise GiaoDichKhongHopLeError(f"Đơn giá của sách {ma_sach or '?'} không hợp lệ.")
        if ma_sach in gop:
            truoc = gop[ma_sach]
            if truoc.don_gia != dong.don_gia:
                raise GiaoDichKhongHopLeError(f"Sách {ma_sach} xuất hiện nhiều lần với đơn giá khác nhau.")
            dong = DongHoaDon(ma_sach, truoc.so_luong + dong.so_luong, dong.don_gia)
        gop[ma_sach] = DongHoaDon(ma_sach, dong.so_luong, dong.don_gia)
    if not gop:
        raise GiaoDichKhongHopLeError("Cần có ít nhất một dòng sách hợp lệ để lập hóa đơn.")
    return gop


def kiem_tra_thay_doi_gia(dong_hang: Iterable[DongHoaDon]) -> list[ThayDoiGia]:
    """CN14 AF-04: so đơn giá trong giao dịch với giá bán hiện hành (không đổi dữ liệu).

    Màn hình lập hóa đơn dùng kết quả để cảnh báo “giá đã thay đổi” và cho chọn
    giữ giá cũ hoặc cập nhật giá mới trước khi gọi ``lap_hoa_don``.
    """
    dong_list = list(dong_hang)
    sach_map = Sach.objects.in_bulk([d.ma_sach for d in dong_list])
    thay_doi = []
    for dong in dong_list:
        sach = sach_map.get(dong.ma_sach)
        if sach and sach.gia_ban_hien_hanh != dong.don_gia:
            thay_doi.append(ThayDoiGia(sach.pk, sach.ten_sach, dong.don_gia, sach.gia_ban_hien_hanh))
    return thay_doi


def _kiem_tra_khach_hang(ma_khach_hang) -> KhachHang | None:
    if not ma_khach_hang:
        return None
    khach = KhachHang.objects.filter(pk=ma_khach_hang).first()
    if khach is None:
        raise GiaoDichKhongHopLeError("Khách hàng được chọn không tồn tại. Vui lòng chọn khách hàng khác hoặc khách lẻ.")
    if not khach.dang_hoat_dong:
        raise GiaoDichKhongHopLeError(
            f"Khách hàng {khach.ma_khach_hang} đã ngừng hoạt động. Vui lòng chọn khách hàng khác hoặc khách lẻ."
        )
    return khach


def _kiem_tra_sach(gop: "OrderedDict[str, DongHoaDon]") -> dict[str, Sach]:
    sach_map = Sach.objects.in_bulk(list(gop))
    loi = []
    for ma_sach in gop:
        sach = sach_map.get(ma_sach)
        if sach is None:
            loi.append(f"Không tìm thấy sách {ma_sach}.")
        elif sach.trang_thai_kinh_doanh != TrangThaiKinhDoanh.DANG_KINH_DOANH:
            loi.append(f"{sach.ten_sach} ({ma_sach}) đã ngừng kinh doanh; vui lòng xóa khỏi giao dịch.")
    if loi:
        raise GiaoDichKhongHopLeError(" ".join(loi), loi)
    return sach_map


def _la_loi_khoa_tam_thoi(error: OperationalError) -> bool:
    """True nếu ``error`` là lỗi SQLite “database is locked”/“database table is locked” (tạm thời)."""
    goc = error.__cause__ if error.__cause__ is not None else error
    ma_loi = getattr(goc, "sqlite_errorcode", None)
    if ma_loi is not None:
        return ma_loi & 0xFF in (_SQLITE_BUSY, _SQLITE_LOCKED)
    thong_bao = str(error).lower()
    return "database is locked" in thong_bao or "database table is locked" in thong_bao


def _giu_khoa_ghi_sqlite() -> None:
    """Lấy khóa ghi SQLite ngay đầu transaction, trước mọi câu đọc.

    Django mở transaction SQLite bằng ``BEGIN`` (DEFERRED): câu đọc đầu tiên giữ
    khóa SHARED, câu ghi đầu tiên mới xin nâng lên RESERVED. Nếu hai thu ngân cùng
    đọc (kiểm tra tồn, sinh mã) rồi cùng ghi, SQLite không thể chờ việc nâng khóa
    (sẽ deadlock) nên trả ngay SQLITE_BUSY → ``OperationalError: database is
    locked``. Một câu UPDATE không đổi dòng nào làm câu lệnh đầu tiên khiến
    transaction xin khóa ghi khi chưa giữ khóa đọc nào – lúc này SQLite chờ theo
    busy timeout (mặc định 5 giây) thay vì báo lỗi, giống ``BEGIN IMMEDIATE``.
    Nhờ đó các lần lập hóa đơn được tuần tự hóa: việc đọc mã lớn nhất trong ngày,
    kiểm tra ``ma_gio_hang`` và INSERT đều diễn ra khi đã giữ khóa ghi, nên không
    có hai giao dịch cùng sinh một mã. CSDL khác không cần (và bỏ qua) bước này.
    Cách này chỉ hiệu quả khi đây là câu lệnh đầu tiên của transaction: nếu bên gọi
    đã đọc CSDL trong transaction của mình thì SQLite không cho chờ nâng khóa.
    """
    if connection.vendor != "sqlite":
        return
    bang = connection.ops.quote_name(HoaDon._meta.db_table)
    cot = connection.ops.quote_name(HoaDon._meta.pk.column)
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {bang} SET {cot} = {cot} WHERE 0 = 1")


def _tao_hoa_don_voi_ma_moi(**fields) -> HoaDon:
    """Sinh mã kế tiếp và INSERT; thử lại (trong savepoint) khi mã vừa sinh đã bị dùng.

    Chỉ ``IntegrityError`` được thử lại ở đây. ``OperationalError`` (CSDL bị khóa)
    phải thoát ra để hủy cả transaction và nhả khóa – thử lại trong cùng
    transaction vẫn giữ khóa đọc nên không bao giờ thành công; ``lap_hoa_don``
    chạy lại toàn bộ transaction cho trường hợp đó.
    """
    loi_cuoi = None
    for _ in range(SO_LAN_THU_SINH_MA):
        hoa_don = HoaDon(ma_hoa_don=HoaDon.sinh_ma_hoa_don(), **fields)
        try:
            with transaction.atomic():
                hoa_don.save(force_insert=True)
            return hoa_don
        except IntegrityError as error:
            da_co = HoaDon.objects.filter(ma_gio_hang=fields["ma_gio_hang"]).first()
            if da_co:
                raise HoaDonDaTonTaiError(da_co) from None
            if not HoaDon.objects.filter(pk=hoa_don.ma_hoa_don).exists():
                raise  # Vi phạm ràng buộc khác, không phải trùng mã: không thử lại.
            loi_cuoi = error
    raise HeThongDangBanError(
        "Không sinh được mã hóa đơn mới sau nhiều lần thử. Vui lòng thử lại."
    ) from loi_cuoi


def _cho_truoc_khi_thu_lai(lan: int) -> None:
    """Chờ ngắn, tăng dần trước lần thử lại (tránh vòng lặp bận)."""
    time.sleep(THOI_GIAN_CHO_THU_LAI * (lan + 1))


def lap_hoa_don(
    *,
    nguoi_lap,
    ma_gio_hang: str,
    dong_hang: Iterable[DongHoaDon],
    ma_khach_hang: str | None = None,
    tham_so_diem: int | None = None,
    thong_tin_mau_in: str = "",
) -> HoaDon:
    """Lập hóa đơn từ một giao dịch/giỏ hàng (CN14 BF-01).

    ``ma_gio_hang``: mã giao dịch nguồn, mỗi giao dịch tối đa một hóa đơn (AF-06).
    ``tham_so_diem``: số tiền cho 1 điểm chốt tại lúc tạo giỏ (CN19); ``None`` = không tích điểm.
    Hóa đơn được lưu ở trạng thái Đã xác nhận / Chưa thanh toán; tồn kho chưa giảm.

    Đồng thời trên SQLite (xem ``_giu_khoa_ghi_sqlite``): trước khi transaction lập hóa
    đơn giữ khóa ghi, hàm không đọc CSDL (chỉ kiểm tra tham số); trùng ``ma_gio_hang``
    được kiểm tra bên trong transaction đó.

    - Gọi ngoài transaction (trường hợp thông thường): các lần gọi song song chờ nhau
      lấy khóa ghi; lỗi khóa tạm thời được chạy lại cả transaction tối đa
      ``SO_LAN_THU_LAP_HOA_DON`` lần, hết lượt thì raise ``HeThongDangBanError``.
    - Gọi trong ``transaction.atomic()`` của bên gọi: chỉ thử MỘT lần (không thể
      rollback/nhả khóa transaction của bên gọi). Nếu đây là thao tác CSDL đầu tiên
      trong transaction đó thì câu đầu tiên vẫn là câu lấy khóa ghi, nên các lần gọi
      song song chờ nhau (tối đa busy timeout của SQLite, mặc định 5 giây) và thành
      công; chờ quá thời gian đó thì raise ``HeThongDangBanError``. Khóa ghi được giữ
      tới khi transaction của bên gọi kết thúc.
    - Nếu bên gọi ĐÃ đọc CSDL trong transaction của mình trước khi gọi hàm này thì
      transaction đã giữ khóa đọc; SQLite không cho chờ nâng khóa nên hàm này không
      thể tránh xung đột: bị tranh chấp sẽ raise ``HeThongDangBanError`` ngay. Bên gọi
      cần lập hóa đơn trước mọi câu đọc, hoặc gọi ngoài transaction.
    """
    ma_gio_hang = str(ma_gio_hang or "").strip()
    if not ma_gio_hang:
        raise GiaoDichKhongHopLeError("Thiếu mã giao dịch nguồn của hóa đơn.")
    if tham_so_diem is not None and (not _la_so_nguyen(tham_so_diem) or tham_so_diem <= 0):
        raise GiaoDichKhongHopLeError("Tham số tích điểm phải là số nguyên lớn hơn 0.")

    # Không truy vấn CSDL ở đây: mọi câu đọc (kể cả kiểm tra trùng giỏ) nằm trong
    # transaction bên dưới, sau khi đã giữ khóa ghi và trong phạm vi thử lại.
    gop = _gop_dong(dong_hang)
    tham_so = dict(
        nguoi_lap=nguoi_lap,
        ma_gio_hang=ma_gio_hang,
        gop=gop,
        ma_khach_hang=ma_khach_hang,
        tham_so_diem=tham_so_diem,
        thong_tin_mau_in=thong_tin_mau_in,
    )
    # Chạy lại cả transaction (giới hạn số lần, có chờ tăng dần) khi CSDL tạm thời
    # bị khóa: transaction lỗi đã rollback và nhả khóa nên lần sau có thể thành
    # công. Nếu đang nằm trong transaction của bên gọi thì không thể nhả khóa ở
    # đây, nên chỉ thử một lần. Lỗi CSDL khác được ném ra nguyên trạng.
    so_lan = 1 if connection.in_atomic_block else SO_LAN_THU_LAP_HOA_DON
    loi_cuoi = None
    for lan in range(so_lan):
        if lan:
            _cho_truoc_khi_thu_lai(lan - 1)
        try:
            return _lap_hoa_don_trong_transaction(**tham_so)
        except OperationalError as error:
            if not _la_loi_khoa_tam_thoi(error):
                raise
            loi_cuoi = error
    raise HeThongDangBanError() from loi_cuoi


def _lap_hoa_don_trong_transaction(
    *, nguoi_lap, ma_gio_hang: str, gop, ma_khach_hang, tham_so_diem, thong_tin_mau_in
) -> HoaDon:
    """Một lần lập hóa đơn: đầu hóa đơn, các dòng và nhật ký trong cùng một transaction."""
    with transaction.atomic():
        _giu_khoa_ghi_sqlite()
        # Kiểm tra trùng giỏ khi đã giữ khóa ghi: không giao dịch nào khác có thể
        # lập hóa đơn cho giỏ này giữa lúc kiểm tra và lúc INSERT.
        da_co = HoaDon.objects.filter(ma_gio_hang=ma_gio_hang).first()
        if da_co:
            raise HoaDonDaTonTaiError(da_co)
        khach = _kiem_tra_khach_hang(ma_khach_hang)
        sach_map = _kiem_tra_sach(gop)
        try:
            ton_kho.kiem_tra_du_ton({ma: dong.so_luong for ma, dong in gop.items()})
        except ton_kho.TonKhoError as error:
            raise GiaoDichKhongHopLeError(error.message) from error

        tong_tien_hang = sum(d.so_luong * d.don_gia for d in gop.values())
        hoa_don = _tao_hoa_don_voi_ma_moi(
            ngay_lap=timezone.now(),
            trang_thai_chung_tu=TrangThaiChungTu.DA_XAC_NHAN,
            trang_thai_thanh_toan=TrangThaiThanhToan.CHUA_THANH_TOAN,
            tong_tien_hang=tong_tien_hang,
            tong_giam_gia=0,
            tong_thanh_toan=tong_tien_hang,
            thong_tin_mau_in_da_ghi_nhan=thong_tin_mau_in or "",
            ma_gio_hang=ma_gio_hang,
            tham_so_diem_da_chot=tham_so_diem if khach else None,
            nguoi_lap=nguoi_lap,
            khach_hang=khach,
        )
        ChiTietHoaDon.objects.bulk_create(
            [
                ChiTietHoaDon(
                    hoa_don=hoa_don,
                    sach_id=ma_sach,
                    so_luong=dong.so_luong,
                    don_gia_da_ghi_nhan=dong.don_gia,
                    ten_sach_da_ghi_nhan=sach_map[ma_sach].ten_sach,
                    thanh_tien=dong.so_luong * dong.don_gia,
                    giam_gia_phan_bo=0,
                    so_tien_thuc_tra=dong.so_luong * dong.don_gia,
                )
                for ma_sach, dong in gop.items()
            ]
        )
        record_audit_log(
            loai_doi_tuong="HoaDon",
            ma_doi_tuong=hoa_don.ma_hoa_don,
            hanh_dong="LAP_HOA_DON",
            tai_khoan=nguoi_lap,
            du_lieu_sau={
                "ma_gio_hang": ma_gio_hang,
                "khach_hang": khach.pk if khach else None,
                "tong_thanh_toan": tong_tien_hang,
                "so_dong": len(gop),
            },
        )
    return hoa_don


def _kiem_tra_so_tien(hoa_don: HoaDon, phuong_thuc, so_tien_khach_tra, da_xac_nhan_nhan_tien) -> int:
    """Trả về tiền trả lại; raise ``SoTienKhongHopLeError`` theo CN16 AF-04/05/06."""
    if phuong_thuc not in PhuongThucThanhToan.values:
        raise SoTienKhongHopLeError(
            "Vui lòng chọn phương thức thanh toán: tiền mặt hoặc chuyển khoản.", field="phuong_thuc"
        )
    if so_tien_khach_tra in (None, ""):
        raise SoTienKhongHopLeError("Vui lòng nhập số tiền khách trả.")
    if not _la_so_nguyen(so_tien_khach_tra) or so_tien_khach_tra <= 0:
        raise SoTienKhongHopLeError("Số tiền phải là số nguyên dương (VNĐ), không có dấu phân cách hay phần thập phân.")

    phai_tra = hoa_don.tong_thanh_toan
    if so_tien_khach_tra < phai_tra:
        con_thieu = phai_tra - so_tien_khach_tra
        raise SoTienKhongHopLeError(
            f"Khách trả thiếu {format_vnd(con_thieu)}. Không hỗ trợ ghi nợ hoặc thanh toán một phần.",
            con_thieu=con_thieu,
        )
    if phuong_thuc == PhuongThucThanhToan.CHUYEN_KHOAN:
        if so_tien_khach_tra > phai_tra:
            raise SoTienKhongHopLeError(
                "Số tiền chuyển khoản vượt giá trị cần thanh toán. Hãy hoàn lại khoản thừa cho khách "
                "và nhập đúng số tiền cần thanh toán."
            )
        if not da_xac_nhan_nhan_tien:
            raise SoTienKhongHopLeError(
                "Vui lòng xác nhận đã kiểm tra nhận đúng, đủ tiền chuyển khoản.", field="da_xac_nhan_nhan_tien"
            )
        return 0
    return so_tien_khach_tra - phai_tra


def _cong_diem(hoa_don: HoaDon, nguoi_thuc_hien):
    """Cộng điểm cho hóa đơn PAID có khách hàng (CN13 BF-02). Trả (kết quả, ghi chú)."""
    if not hoa_don.khach_hang_id or not hoa_don.tham_so_diem_da_chot:
        return None, ""
    khach = hoa_don.khach_hang
    if not khach.dang_hoat_dong:
        # Khách đã ngừng hoạt động sau khi lập hóa đơn: không cộng điểm mới
        # (CN13) nhưng vẫn hoàn tất thanh toán đã nhận tiền.
        return None, f"Khách hàng {khach.ma_khach_hang} đã ngừng hoạt động nên không được cộng điểm."
    ket_qua = diem_services.cong_diem_ban_hang(
        ma_khach_hang=khach.pk,
        ma_hoa_don=hoa_don.ma_hoa_don,
        gia_tri_thanh_toan=hoa_don.tong_thanh_toan,
        so_tien_moi_diem=hoa_don.tham_so_diem_da_chot,
        nguoi_thuc_hien=nguoi_thuc_hien,
    )
    if ket_qua is None:
        return None, "Giá trị hóa đơn chưa đủ để phát sinh điểm."
    LichSuDiem.objects.filter(pk=ket_qua.lich_su.pk, hoa_don__isnull=True).update(hoa_don=hoa_don)
    return ket_qua, f"Cộng {ket_qua.lich_su.so_diem_thay_doi} điểm cho khách hàng {khach.ma_khach_hang}."


@transaction.atomic
def ghi_nhan_thanh_toan(
    *,
    ma_hoa_don: str,
    nguoi_thuc_hien,
    phuong_thuc: str,
    so_tien_khach_tra: int,
    da_xac_nhan_nhan_tien: bool = False,
) -> KetQuaThanhToan:
    """Ghi nhận thanh toán đủ cho hóa đơn (CN16 BF-01) – tích hợp tồn kho và điểm (S8-T04).

    Thứ tự trong một transaction: khóa hóa đơn → kiểm tra trạng thái, số tiền →
    trừ tồn (khóa dòng tồn, kiểm tra lại đủ tồn) → tạo ``ThanhToan`` → PAID →
    cộng điểm → nhật ký. Lỗi ở bất kỳ bước nào: raise ``HoaDonError`` /
    ``TonKhoError`` / ``DiemError`` và không giữ thay đổi nào.
    Kiểm tra quyền/phạm vi hóa đơn do view thực hiện trước khi gọi.
    """
    hoa_don = (
        HoaDon.objects.select_for_update(of=("self",))
        .select_related("khach_hang")
        .filter(pk=ma_hoa_don)
        .first()
    )
    if hoa_don is None:
        raise HoaDonKhongTonTaiError("Không tìm thấy hóa đơn.")
    if hoa_don.da_thanh_toan or ThanhToan.objects.filter(hoa_don=hoa_don).exists():
        raise HoaDonDaThanhToanError(
            f"Hóa đơn {hoa_don.ma_hoa_don} đã được thanh toán; không ghi nhận thêm và không giảm tồn lần nữa."
        )
    if hoa_don.trang_thai_chung_tu != TrangThaiChungTu.DA_XAC_NHAN:
        raise TrangThaiHoaDonKhongHopLeError(
            f"Hóa đơn {hoa_don.ma_hoa_don} đang ở trạng thái “{hoa_don.get_trang_thai_chung_tu_display()}”, "
            "không được thanh toán."
        )

    tien_tra_lai = _kiem_tra_so_tien(hoa_don, phuong_thuc, so_tien_khach_tra, da_xac_nhan_nhan_tien)

    dong_ban = list(hoa_don.chi_tiet.values_list("sach_id", "so_luong"))
    ket_qua_ton = ton_kho.tru_ton_kho(dong_ban)

    thanh_toan = ThanhToan.objects.create(
        ma_thanh_toan=f"TT{hoa_don.ma_hoa_don.removeprefix('HD')}",
        hoa_don=hoa_don,
        phuong_thuc=phuong_thuc,
        so_tien_khach_tra=so_tien_khach_tra,
        so_tien_thuc_thu=hoa_don.tong_thanh_toan,
        tien_tra_lai=tien_tra_lai,
        nguoi_thu=nguoi_thuc_hien,
    )
    hoa_don.trang_thai_thanh_toan = TrangThaiThanhToan.PAID
    hoa_don.save(update_fields=["trang_thai_thanh_toan"])

    ket_qua_diem, ghi_chu_diem = _cong_diem(hoa_don, nguoi_thuc_hien)

    record_audit_log(
        loai_doi_tuong="HoaDon",
        ma_doi_tuong=hoa_don.ma_hoa_don,
        hanh_dong="GHI_NHAN_THANH_TOAN",
        tai_khoan=nguoi_thuc_hien,
        du_lieu_truoc={"trang_thai_thanh_toan": TrangThaiThanhToan.CHUA_THANH_TOAN},
        du_lieu_sau={
            "trang_thai_thanh_toan": TrangThaiThanhToan.PAID,
            "ma_thanh_toan": thanh_toan.ma_thanh_toan,
            "phuong_thuc": phuong_thuc,
            "so_tien_thuc_thu": thanh_toan.so_tien_thuc_thu,
            "tien_tra_lai": tien_tra_lai,
            "ton_kho": {k.ma_sach: [k.ton_truoc, k.ton_sau] for k in ket_qua_ton},
            "diem": ket_qua_diem.lich_su.so_diem_thay_doi if ket_qua_diem else 0,
        },
    )
    return KetQuaThanhToan(hoa_don, thanh_toan, tien_tra_lai, ket_qua_diem, ghi_chu_diem)
