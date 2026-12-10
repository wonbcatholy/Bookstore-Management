from django.core.management.base import BaseCommand
from django.db import transaction

from apps.customers.models import KhachHang, TrangThaiKhachHang

KHACH_HANG_MAU = [
    ("KH0001", "Nguyễn Thị Lan", "0901234567", "lan.nguyen@example.com", TrangThaiKhachHang.DANG_HOAT_DONG, None),
    ("KH0002", "Trần Văn Minh", "0912345678", "minh.tran@example.com", TrangThaiKhachHang.DANG_HOAT_DONG, None),
    ("KH0003", "Lê Hoàng Nam", "0987654321", None, TrangThaiKhachHang.DANG_HOAT_DONG, None),
    ("KH0004", "Phạm Thu Hà", "0933221100", "ha.pham@example.com", TrangThaiKhachHang.DANG_HOAT_DONG, None),
    ("KH0005", "Võ Quốc Bảo", "0977889900", None, TrangThaiKhachHang.NGUNG_HOAT_DONG, "Khách yêu cầu ngừng sử dụng hồ sơ"),
]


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

        self.stdout.write(
            self.style.SUCCESS(
                f"Đã tạo {tao_moi} khách hàng mẫu (tổng: {KhachHang.objects.count()})."
            )
        )
