"""Management command to seed demo Vietnamese book suppliers (CN09)."""

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from apps.inventory.models import NhaCungCap, TrangThaiHopTac

NHA_CUNG_CAP_MAU: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "NCC01",
        "Công ty CP Phát hành Sách TP.HCM (FAHASA)",
        "0901200001",
        "60-62 Lê Lợi, Phường Bến Nghé, Quận 1, TP. Hồ Chí Minh",
        "contact@fahasa.example.vn",
        "0304132047",
    ),
    (
        "NCC02",
        "Công ty TNHH Văn hóa và Truyền thông Nhã Nam",
        "0902200002",
        "59 Đỗ Quang, Phường Trung Hòa, Quận Cầu Giấy, Hà Nội",
        "info@nhanam.example.vn",
        "0101641781",
    ),
    (
        "NCC03",
        "Công ty CP Văn hóa Phương Nam",
        "0903200003",
        "940 Đường 3/2, Phường 15, Quận 11, TP. Hồ Chí Minh",
        "cskh@phuongnambook.example.vn",
        "0301860552",
    ),
    (
        "NCC04",
        "Công ty CP Sách Alpha (Alpha Books)",
        "0904200004",
        "176 Thái Hà, Phường Trung Liệt, Quận Đống Đa, Hà Nội",
        "info@alphabooks.example.vn",
        "0101606020",
    ),
    (
        "NCC05",
        "Nhà xuất bản Kim Đồng - Chi nhánh phát hành",
        "0905200005",
        "55 Quang Trung, Phường Nguyễn Du, Quận Hai Bà Trưng, Hà Nội",
        "phathanh@nxbkimdong.example.vn",
        "0100112209",
    ),
)


class Command(BaseCommand):
    help = "Khởi tạo dữ liệu mẫu cho danh sách nhà cung cấp (CN09)."

    @transaction.atomic
    def handle(self, *args, **options):
        created_count = 0
        for ma, ten, sdt, dia_chi, email, ma_so_thue in NHA_CUNG_CAP_MAU:
            exists = NhaCungCap.objects.filter(
                Q(ma_nha_cung_cap=ma) | Q(ma_so_thue=ma_so_thue)
            ).exists()
            if exists:
                continue
            NhaCungCap.objects.create(
                ma_nha_cung_cap=ma,
                ten_nha_cung_cap=ten,
                so_dien_thoai=sdt,
                dia_chi=dia_chi,
                email=email,
                ma_so_thue=ma_so_thue,
                trang_thai_hop_tac=TrangThaiHopTac.DANG_HOP_TAC,
            )
            created_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Đã tạo {created_count} nhà cung cấp mẫu (tổng: {NhaCungCap.objects.count()})."
            )
        )
