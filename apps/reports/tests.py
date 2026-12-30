from datetime import timedelta
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth import get_user_model
from apps.sales.test_transactions import _DuLieuThanhToan
from apps.sales import return_services as svc
from apps.sales.models import YeuCauHuyHoanTra as YC

class ReportTests(_DuLieuThanhToan, TestCase):
    def setUp(self):
        self.tao_du_lieu()
        self.admin = get_user_model().objects.create_superuser('report_admin', password='test')
        self.client.force_login(self.admin)
    def test_invalid_period(self):
        for data in ({'tu_ngay':'bad'}, {'tu_ngay':'2026-12-30','den_ngay':'2026-12-01'}):
            response=self.client.get(reverse('reports:dashboard'),data)
            self.assertTrue(response.context['invalid_period'])
    def test_refund_in_later_period(self):
        hd=self.lap(); self.tra(hd.pk,200000)
        hd.thanh_toan.thoi_diem=timezone.now()-timedelta(days=2)
        hd.thanh_toan.save(update_fields=['thoi_diem'])
        line=hd.chi_tiet.first()
        yc=svc.luu_yeu_cau(user=self.admin,hoa_don_id=hd.pk,loai=YC.Loai.HOAN_TRA,ly_do='Test',so_luong={line.pk:2})
        svc.xu_ly(user=self.admin,yeu_cau_id=yc.pk,duyet=True,da_nhan_sach=True,da_hoan_tien=True,tien_xac_nhan=100000,so_luong_thuc_nhan={line.pk:1},ma_doi_chieu='R1')
        today=timezone.localdate().isoformat()
        response=self.client.get(reverse('reports:dashboard'),{'tu_ngay':today,'den_ngay':today})
        self.assertEqual(response.context['gross_revenue'],0)
        self.assertEqual(response.context['refunded_amount'],100000)
        self.assertEqual(response.context['sales_rows'][0]['net'],-1)
