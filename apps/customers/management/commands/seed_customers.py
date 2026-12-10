from django.core.management.base import BaseCommand
from django.db import transaction

from apps.customers.models import (
    KhachHang,
    LoaiPhatSinhDiem,
    NguonPhatSinhDiem,
    TrangThaiKhachHang,
)
from apps.customers.services import ghi_nhan_diem

KHACH_HANG_MAU = [
    ("KH0001", "Nguyễn Thị Lan", "0901234567", "lan.nguyen@example.com", TrangThaiKhachHang.DANG_HOAT_DONG, None),
    ("KH0002", "Trần Văn Minh", "0912345678", "minh.tran@example.com", TrangThaiKhachHang.DANG_HOAT_DONG, None),
    ("KH0003", "Lê Hoàng Nam", "0987654321", None, TrangThaiKhachHang.DANG_HOAT_DONG, None),
    ("KH0004", "Phạm Thu Hà", "0933221100", "ha.pham@example.com", TrangThaiKhachHang.DANG_HOAT_DONG, None),
    ("KH0005", "Võ Quốc Bảo", "0977889900", None, TrangThaiKhachHang.NGUNG_HOAT_DONG, "Khách yêu cầu ngừng sử dụng hồ sơ"),
]

# Điểm đầu kỳ theo dữ liệu chuyển đổi (CN13 AF-03: nhập một lần cho khách cũ).
DIEM_DAU_KY = {"KH0001": 120, "KH0002": 45, "KH0005": 30}


class Command(BaseCommand):
    help = "Khởi tạo dữ liệu mẫu cho phân hệ khách hàng"

    @transaction.atomic
    def handle(self, *args, **options):
        tao_moi = 0
        for ma, ho_ten, sdt, email, trang_thai, ly_do in KHACH_HANG_MAU:
            _, created = KhachHang.objects.get_or_create(
                so_dien_thoai=sdt,
                defaults={
                    "ma_khach_hang": ma,
                    "ho_ten": ho_ten,
                    "email": email,
                    "trang_thai": trang_thai,
                    "ly_do_ngung_hoat_dong": ly_do,
                },
            )
            tao_moi += int(created)

        for khach in KhachHang.objects.filter(ma_khach_hang__in=DIEM_DAU_KY):
            ghi_nhan_diem(
                ma_khach_hang=khach.pk,
                so_diem_thay_doi=DIEM_DAU_KY[khach.pk],
                loai_phat_sinh=LoaiPhatSinhDiem.DIEU_CHINH,
                nguon_phat_sinh=NguonPhatSinhDiem.DIEM_DAU_KY,
                ma_nguon_phat_sinh=f"DAU_KY_{khach.pk}",
                ma_khoa_chong_trung=f"DAU_KY:{khach.pk}",
                tham_so_diem_ap_dung=0,
                ly_do="Điểm đầu kỳ theo dữ liệu chuyển đổi",
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Đã tạo {tao_moi} khách hàng mẫu (tổng: {KhachHang.objects.count()})."
            )
        )
