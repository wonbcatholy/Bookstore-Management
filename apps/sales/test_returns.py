from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse
from .test_transactions import _DuLieuThanhToan
from . import return_services as svc
from .models import YeuCauHuyHoanTra as YC, TrangThaiChungTu


class ReturnTests(_DuLieuThanhToan, TestCase):
    def setUp(self):
        self.tao_du_lieu()
        self.admin = get_user_model().objects.create_superuser('admin_test', password='test')
        self.hd = self.lap()

    def create(self, paid=False):
        if paid:
            self.tra(self.hd.pk, 200000)
        return svc.luu_yeu_cau(user=self.admin, hoa_don_id=self.hd.pk, loai=YC.Loai.HOAN_TRA if paid else YC.Loai.HUY, ly_do='Test', so_luong={self.hd.chi_tiet.first().pk:1} if paid else {})

    def test_cancel(self):
        yc=self.create()
        before=self.trang_thai()
        svc.xu_ly(user=self.admin, yeu_cau_id=yc.pk, duyet=True)
        self.hd.refresh_from_db()
        self.assertEqual(self.hd.trang_thai_chung_tu, TrangThaiChungTu.DA_HUY)
        self.assertEqual(before,self.trang_thai())
        with self.assertRaises(ValidationError):
            svc.xu_ly(user=self.admin, yeu_cau_id=yc.pk, duyet=True)

    def test_return(self):
        yc=self.create(True)
        svc.xu_ly(user=self.admin, yeu_cau_id=yc.pk, duyet=True, da_nhan_sach=True, da_hoan_tien=True,tien_xac_nhan=100000, so_luong_thuc_nhan={self.hd.chi_tiet.first().pk:1}, ma_doi_chieu="REF-1")
        yc.refresh_from_db()
        self.assertEqual(yc.diem_tru,10)
        self.assertEqual(self.trang_thai()['ton']['S01'],99)
        self.assertEqual(self.trang_thai()['diem'],10)

    def test_rollback(self):
        yc=self.create(True)
        before=self.trang_thai()
        with patch('apps.sales.return_services.record_audit_log',side_effect=DatabaseError('test')):
            with self.assertRaises(DatabaseError):
                svc.xu_ly(user=self.admin,yeu_cau_id=yc.pk,duyet=True,da_nhan_sach=True,da_hoan_tien=True,tien_xac_nhan=100000, so_luong_thuc_nhan={self.hd.chi_tiet.first().pk:1}, ma_doi_chieu="REF-1")
        self.assertEqual(before,self.trang_thai())
        yc.refresh_from_db()
        self.assertEqual(yc.trang_thai,YC.TrangThai.CHO)

    def test_permissions_and_pages(self):
        yc=self.create()
        with self.assertRaises(PermissionDenied):
            svc.xu_ly(user=self.sales,yeu_cau_id=yc.pk,duyet=True)
        self.client.force_login(self.admin)
        for name,args in [('return_list',[]),('return_detail',[yc.pk]),('return_edit',[yc.pk])]:
            self.assertEqual(self.client.get(reverse('sales:'+name,args=args)).status_code,200)

    def test_reject(self):
        yc=self.create()
        svc.xu_ly(user=self.admin,yeu_cau_id=yc.pk,duyet=False,ly_do_tu_choi='Không hợp lệ')
        yc.refresh_from_db()
        self.assertEqual(yc.trang_thai,YC.TrangThai.TU_CHOI)

    def test_admin_draft_confirm_and_delete(self):
        self.client.force_login(self.admin)
        self.hd.trang_thai_chung_tu = TrangThaiChungTu.NHAP
        self.hd.save(update_fields=['trang_thai_chung_tu'])
        url=reverse('sales:invoice_draft_action',args=[self.hd.pk])
        self.assertEqual(self.client.post(url,{'action':'confirm'}).status_code,302)
        self.hd.refresh_from_db()
        self.assertEqual(self.hd.trang_thai_chung_tu,TrangThaiChungTu.DA_XAC_NHAN)
        self.hd.trang_thai_chung_tu=TrangThaiChungTu.NHAP
        self.hd.save(update_fields=['trang_thai_chung_tu'])
        self.assertEqual(self.client.post(url,{'action':'delete'}).status_code,302)
        self.assertFalse(type(self.hd).objects.filter(pk=self.hd.pk).exists())
