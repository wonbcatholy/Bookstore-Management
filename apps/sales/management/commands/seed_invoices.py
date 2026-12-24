"""Tạo hóa đơn mẫu (CN14) và thanh toán mẫu (CN16) qua đúng service nghiệp vụ.

Yêu cầu chạy trước: seed_data, seed_demo_users, seed_imports (có tồn kho),
seed_customers. Chạy lại an toàn: giao dịch mẫu đã có hóa đơn sẽ được bỏ qua.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.books.models import Sach, TrangThaiKinhDoanh
from apps.customers.models import KhachHang
from apps.sales import services
from apps.sales.models import HoaDon, PhuongThucThanhToan

SALES_USERNAME = "sales_demo"
THAM_SO_DIEM_MAU = 10000  # 10.000 ₫ = 1 điểm (giá trị mẫu cố định cho dữ liệu seed)
# (mã giao dịch, mã khách hàng hoặc None, [(vị trí sách, số lượng)], thanh toán)
GIAO_DICH_MAU = [
    ("SEED-GH-01", "KH0001", [(0, 2), (1, 1)], PhuongThucThanhToan.TIEN_MAT),
    ("SEED-GH-02", None, [(2, 1)], PhuongThucThanhToan.CHUYEN_KHOAN),
    ("SEED-GH-03", "KH0002", [(3, 1), (4, 3)], PhuongThucThanhToan.TIEN_MAT),
    ("SEED-GH-04", "KH0003", [(5, 1)], None),
    ("SEED-GH-05", None, [(6, 2)], None),
]


class Command(BaseCommand):
    help = "Khởi tạo hóa đơn và thanh toán mẫu cho phân hệ bán hàng"

    def handle(self, *args, **options):
        nguoi_lap = get_user_model().objects.filter(username=SALES_USERNAME).first()
        if nguoi_lap is None:
            raise CommandError("Chưa có tài khoản sales_demo. Hãy chạy seed_demo_users trước.")
        sach = list(
            Sach.objects.filter(
                trang_thai_kinh_doanh=TrangThaiKinhDoanh.DANG_KINH_DOANH, ton_kho__so_luong_ton__gte=5
            ).order_by("ma_sach")[:7]
        )
        if len(sach) < 7:
            raise CommandError("Cần ít nhất 7 sách đang kinh doanh còn tồn ≥ 5. Hãy chạy seed_data và seed_imports trước.")

        tao_moi = da_tra = 0
        for ma_gio_hang, ma_khach, dong, phuong_thuc in GIAO_DICH_MAU:
            if HoaDon.objects.filter(ma_gio_hang=ma_gio_hang).exists():
                continue
            if ma_khach and not KhachHang.objects.filter(pk=ma_khach, trang_thai="DANG_HOAT_DONG").exists():
                ma_khach = None
            hoa_don = services.lap_hoa_don(
                nguoi_lap=nguoi_lap,
                ma_gio_hang=ma_gio_hang,
                dong_hang=[services.DongHoaDon(sach[i].pk, sl, sach[i].gia_ban_hien_hanh) for i, sl in dong],
                ma_khach_hang=ma_khach,
                tham_so_diem=THAM_SO_DIEM_MAU,
                thong_tin_mau_in="Nhà sách UIT\nKhu phố 6, P. Linh Trung, TP. Thủ Đức\nĐT: 0281234567",
            )
            tao_moi += 1
            if phuong_thuc:
                services.ghi_nhan_thanh_toan(
                    ma_hoa_don=hoa_don.pk,
                    nguoi_thuc_hien=nguoi_lap,
                    phuong_thuc=phuong_thuc,
                    so_tien_khach_tra=hoa_don.tong_thanh_toan,
                    da_xac_nhan_nhan_tien=True,
                )
                da_tra += 1

        self.stdout.write(self.style.SUCCESS(
            f"Đã tạo {tao_moi} hóa đơn mẫu, {da_tra} đã thanh toán (tổng hóa đơn: {HoaDon.objects.count()})."
        ))
