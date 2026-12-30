"""CN17: mọi thay đổi nghiệp vụ qua transaction và khóa hóa đơn gốc."""
from datetime import timedelta
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from apps.accounts.roles import ADMIN, get_user_roles
from apps.common.db import giao_dich_ghi
from apps.common.models import record_audit_log
from apps.customers.models import LichSuDiem
from apps.customers.services import tru_diem_huy_hoan_tra
from apps.inventory.services import cong_ton_kho
from .models import HoaDon, ChiTietHoanTra, YeuCauHuyHoanTra as YC, TrangThaiChungTu


def kiem_tra_admin(user):
    if not user.is_active or ADMIN not in get_user_roles(user):
        raise PermissionDenied('Chỉ Admin được xử lý hủy và hoàn trả.')


def so_luong_da_tra(dong):
    return dong.chi_tiet_hoan_tra.filter(yeu_cau__trang_thai=YC.TrangThai.HOAN_TAT).aggregate(n=Sum(Coalesce('so_luong_thuc_nhan','so_luong')))['n'] or 0


def kiem_tra(hoa_don, loai, so_luong):
    if loai == YC.Loai.HUY:
        if not hoa_don.cho_thanh_toan or so_luong:
            raise ValidationError('Chỉ hủy toàn bộ hóa đơn chưa thanh toán.')
        return []
    if loai != YC.Loai.HOAN_TRA or not hoa_don.da_thanh_toan or hoa_don.trang_thai_chung_tu != TrangThaiChungTu.DA_XAC_NHAN:
        raise ValidationError('Hóa đơn không đủ điều kiện hoàn trả.')
    if not hasattr(hoa_don, 'thanh_toan') or timezone.now() > hoa_don.thanh_toan.thoi_diem + timedelta(days=7):
        raise ValidationError('Đã quá thời hạn hoàn trả 7 ngày hoặc thiếu thanh toán.')
    if not so_luong:
        raise ValidationError('Chọn ít nhất một sách hoàn trả.')
    ket_qua = []
    for pk, n in so_luong.items():
        dong = hoa_don.chi_tiet.filter(pk=pk).first()
        if not dong or type(n) is not int or n <= 0:
            raise ValidationError('Dòng sách hoặc số lượng không hợp lệ.')
        da_tra = so_luong_da_tra(dong)
        if da_tra + n > dong.so_luong:
            raise ValidationError(f'{dong.ten_sach_da_ghi_nhan}: vượt số lượng còn được trả.')
        # Phân bổ lũy kế để không mất phần dư VNĐ khi hoàn nhiều lần.
        tien = dong.so_tien_thuc_tra * (da_tra+n)//dong.so_luong - dong.so_tien_thuc_tra * da_tra//dong.so_luong
        ket_qua.append((dong,n,tien))
    return ket_qua


@giao_dich_ghi(HoaDon)
def luu_yeu_cau(*, user, hoa_don_id, loai, ly_do, so_luong, yeu_cau_id=None):
    kiem_tra_admin(user)
    hoa_don = HoaDon.objects.select_for_update().get(pk=hoa_don_id)
    if not ly_do.strip():
        raise ValidationError('Vui lòng nhập lý do.')
    rows = kiem_tra(hoa_don, loai, so_luong)
    if yeu_cau_id:
        yc = YC.objects.select_for_update().get(pk=yeu_cau_id, hoa_don=hoa_don)
        if yc.trang_thai != YC.TrangThai.CHO:
            raise ValidationError('Yêu cầu đã xử lý.')
        yc.chi_tiet.all().delete()
    else:
        yc = YC(hoa_don=hoa_don, nguoi_tao=user)
    yc.loai, yc.ly_do, yc.tien_hoan = loai, ly_do.strip(), sum(t for _,_,t in rows)
    yc.save()
    ChiTietHoanTra.objects.bulk_create([ChiTietHoanTra(yeu_cau=yc, chi_tiet_hoa_don=d, so_luong=n, tien_hoan=t) for d,n,t in rows])
    record_audit_log(loai_doi_tuong="YEU_CAU_HUY_HOAN_TRA", ma_doi_tuong=str(yc.pk), hanh_dong="CN17_SAVE", tai_khoan=user, ly_do=yc.ly_do)
    return yc


@giao_dich_ghi(HoaDon)
def xu_ly(*, user, yeu_cau_id, duyet, ly_do_tu_choi='', da_nhan_sach=False, da_hoan_tien=False, tien_xac_nhan=None, so_luong_thuc_nhan=None, ma_doi_chieu=""):
    kiem_tra_admin(user)
    hd_id = YC.objects.values_list('hoa_don_id', flat=True).get(pk=yeu_cau_id)
    hd = HoaDon.objects.select_for_update().get(pk=hd_id)
    yc = YC.objects.select_for_update().get(pk=yeu_cau_id)
    if yc.trang_thai != YC.TrangThai.CHO:
        raise ValidationError('Yêu cầu đã xử lý, không được xử lý lặp.')
    if not duyet:
        if not ly_do_tu_choi.strip():
            raise ValidationError('Vui lòng nhập lý do từ chối.')
        yc.ly_do_tu_choi = ly_do_tu_choi.strip()
        yc.trang_thai = YC.TrangThai.TU_CHOI
    else:
        requested = dict(yc.chi_tiet.values_list('chi_tiet_hoa_don_id','so_luong'))
        if yc.loai == YC.Loai.HOAN_TRA:
            if so_luong_thuc_nhan is None or set(so_luong_thuc_nhan) != set(requested) or any(type(n) is not int or n < 0 or n > requested[k] for k,n in so_luong_thuc_nhan.items()):
                raise ValidationError('Số lượng thực nhận không hợp lệ.')
            ma_doi_chieu = ma_doi_chieu.strip()
            if not ma_doi_chieu or len(ma_doi_chieu) > 255 or YC.objects.filter(ma_doi_chieu=ma_doi_chieu).exists():
                raise ValidationError('Mã đối chiếu hoàn tiền bắt buộc và duy nhất.')
            rows = kiem_tra(hd, yc.loai, {k:n for k,n in so_luong_thuc_nhan.items() if n})
            yc.ma_doi_chieu = ma_doi_chieu
        else:
            rows = kiem_tra(hd, yc.loai, requested)
        if yc.loai == YC.Loai.HUY:
            hd.trang_thai_chung_tu = TrangThaiChungTu.DA_HUY
            hd.save(update_fields=['trang_thai_chung_tu'])
        else:
            tien = sum(t for _,_,t in rows)
            truoc = hd.yeu_cau_huy_hoan_tra.filter(trang_thai=YC.TrangThai.HOAN_TAT).aggregate(n=Sum('tien_hoan'))['n'] or 0
            if truoc+tien > hd.thanh_toan.so_tien_thuc_thu:
                raise ValidationError('Tổng tiền hoàn vượt thanh toán gốc.')
            if not da_nhan_sach or not da_hoan_tien or tien_xac_nhan != tien:
                raise ValidationError(f'Cần xác nhận sách đủ điều kiện và đã hoàn đúng {tien} VNĐ.')
            cong_ton_kho({d.sach_id:n for d,n,_ in rows})
            yc.chi_tiet.update(so_luong_thuc_nhan=0, tien_hoan=0)
            for d,n,t in rows:
                yc.chi_tiet.filter(chi_tiet_hoa_don=d).update(tien_hoan=t, so_luong_thuc_nhan=n)
            goc = LichSuDiem.objects.filter(ma_khoa_chong_trung=f'CONG:HD:{hd.pk}').first()
            if goc and hd.tong_thanh_toan:
                diem = goc.so_diem_thay_doi*(truoc+tien)//hd.tong_thanh_toan - goc.so_diem_thay_doi*truoc//hd.tong_thanh_toan
                if diem:
                    tru_diem_huy_hoan_tra(ma_khach_hang=hd.khach_hang_id, ma_yeu_cau=str(yc.pk), so_diem_tru=diem, tham_so_diem_ap_dung=goc.tham_so_diem_ap_dung, nguoi_thuc_hien=user, ly_do=yc.ly_do[:255])
                yc.diem_tru = diem
            yc.tien_hoan, yc.da_nhan_sach, yc.da_hoan_tien = tien, True, True
        yc.trang_thai = YC.TrangThai.HOAN_TAT
    yc.nguoi_xu_ly, yc.ngay_xu_ly = user, timezone.now()
    yc.save()
    record_audit_log(loai_doi_tuong="YEU_CAU_HUY_HOAN_TRA", ma_doi_tuong=str(yc.pk), hanh_dong="CN17_PROCESS", tai_khoan=user, du_lieu_sau={"trang_thai":yc.trang_thai,"tien_hoan":yc.tien_hoan,"diem_tru":yc.diem_tru})
    return yc
