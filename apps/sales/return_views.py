from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from apps.customers.services import DiemError
from apps.inventory.services import TonKhoError
from .models import HoaDon, YeuCauHuyHoanTra as YC
from . import return_services as svc


@login_required
@require_http_methods(['GET'])
def return_list(request):
    svc.kiem_tra_admin(request.user)
    q = request.GET.get('q', '').strip()
    invoices = HoaDon.objects.filter(ma_hoa_don__icontains=q)[:50]
    return render(request, 'sales/return_list.html', {'invoices': invoices, 'requests': YC.objects.select_related('hoa_don')[:100], 'q':q})


@login_required
@require_http_methods(['GET','POST'])
def return_form(request, ma_hoa_don=None, pk=None):
    svc.kiem_tra_admin(request.user)
    yc = get_object_or_404(YC, pk=pk) if pk else None
    if yc and yc.trang_thai != YC.TrangThai.CHO:
        return redirect('sales:return_detail', pk=pk)
    hd = yc.hoa_don if yc else get_object_or_404(HoaDon, pk=ma_hoa_don)
    old = dict(yc.chi_tiet.values_list('chi_tiet_hoa_don_id','so_luong')) if yc else {}
    error = ''
    reason = yc.ly_do if yc else ''
    if request.method == 'POST':
        reason = request.POST.get('ly_do','')
        try:
            old = {d.pk:int(request.POST.get(f'qty_{d.pk}', '0') or '0') for d in hd.chi_tiet.all()} if hd.da_thanh_toan else {}
            obj = svc.luu_yeu_cau(user=request.user, hoa_don_id=hd.pk, loai=YC.Loai.HOAN_TRA if hd.da_thanh_toan else YC.Loai.HUY, ly_do=reason, so_luong={k:v for k,v in old.items() if v}, yeu_cau_id=pk)
            return redirect('sales:return_detail', pk=obj.pk)
        except (ValidationError, ValueError, DatabaseError) as exc:
            error = str(exc) if not isinstance(exc, DatabaseError) else 'Không thể lưu yêu cầu. Vui lòng kiểm tra lại.'
    rows = [(d, d.so_luong-svc.so_luong_da_tra(d),old.get(d.pk,0)) for d in hd.chi_tiet.all()]
    return render(request,'sales/return_form.html',{'hd':hd,'rows':rows,'reason':reason,'error':error})


@login_required
@require_http_methods(['GET','POST'])
def return_detail(request, pk):
    svc.kiem_tra_admin(request.user)
    yc = get_object_or_404(YC, pk=pk)
    error = ''
    if request.method == 'POST':
        try:
            action = request.POST.get('action')
            if action not in ('approve','reject'):
                raise ValidationError('Thao tác không hợp lệ.')
            svc.xu_ly(user=request.user, yeu_cau_id=pk, duyet=action=='approve', ly_do_tu_choi=request.POST.get('ly_do_tu_choi',''), da_nhan_sach=request.POST.get('da_nhan_sach')=='on', da_hoan_tien=request.POST.get('da_hoan_tien')=='on', tien_xac_nhan=int(request.POST.get('tien_xac_nhan') or 0), so_luong_thuc_nhan={d.chi_tiet_hoa_don_id:int(request.POST.get(f'received_{d.pk}', '0')) for d in yc.chi_tiet.all()}, ma_doi_chieu=request.POST.get('ma_doi_chieu',''))
            return redirect('sales:return_detail', pk=pk)
        except (ValidationError, ValueError, DiemError, TonKhoError, DatabaseError) as exc:
            error = str(exc) if not isinstance(exc, DatabaseError) else 'Không thể hoàn tất. Kiểm tra trạng thái trước khi thử lại.'
    return render(request,'sales/return_detail.html',{'yc':yc,'error':error})
