from django.core.management.base import BaseCommand
from django.db import transaction

from apps.books.models import (
    Sach,
    TacGia,
    TheLoai,
    NhaXuatBan,
    SachTacGia,
    SachTheLoai,
)


class Command(BaseCommand):
    help = "Khoi tao du lieu mau cho phan he sach"

    @transaction.atomic
    def handle(self, *args, **options):

        # ==============================
        # NHA XUAT BAN
        # ==============================

        nxb, _ = NhaXuatBan.objects.get_or_create(
            ma_nha_xuat_ban="NXB01",
            defaults={
                "ten_nha_xuat_ban": "NXB Minh họa"
            }
        )

        # ==============================
        # TAC GIA
        # ==============================

        tg1, _ = TacGia.objects.get_or_create(
            ma_tac_gia="TG01",
            defaults={
                "ten_tac_gia": "Nguyễn Minh"
            }
        )

        tg2, _ = TacGia.objects.get_or_create(
            ma_tac_gia="TG02",
            defaults={
                "ten_tac_gia": "Trần Anh"
            }
        )

        # ==============================
        # THE LOAI
        # ==============================

        tl1, _ = TheLoai.objects.get_or_create(
            ma_the_loai="TL01",
            defaults={
                "ten_the_loai": "Văn học"
            }
        )

        tl2, _ = TheLoai.objects.get_or_create(
            ma_the_loai="TL02",
            defaults={
                "ten_the_loai": "Công nghệ thông tin"
            }
        )

        # ==============================
        # SACH
        # ==============================

        sach1, _ = Sach.objects.get_or_create(
            ma_sach="S01",
            defaults={
                "isbn": "9780306406157",
                "ten_sach": "Sách văn học mẫu",
                "nam_xuat_ban": 2024,
                "gia_ban_hien_hanh": 100000,
                "nha_xuat_ban": nxb,
            }
        )

        sach2, _ = Sach.objects.get_or_create(
            ma_sach="S02",
            defaults={
                "isbn": "9780132350884",
                "ten_sach": "Sách lập trình mẫu",
                "nam_xuat_ban": 2025,
                "gia_ban_hien_hanh": 150000,
                "nha_xuat_ban": nxb,
            }
        )

        # ==============================
        # LIEN KET SACH - TAC GIA
        # ==============================

        SachTacGia.objects.get_or_create(
            sach=sach1,
            tac_gia=tg1
        )

        SachTacGia.objects.get_or_create(
            sach=sach2,
            tac_gia=tg2
        )

        # ==============================
        # LIEN KET SACH - THE LOAI
        # ==============================

        SachTheLoai.objects.get_or_create(
            sach=sach1,
            the_loai=tl1
        )

        SachTheLoai.objects.get_or_create(
            sach=sach2,
            the_loai=tl2
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Seed data successfully!"
            )
        )