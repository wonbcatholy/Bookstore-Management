from django.test import TestCase
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.core.management import call_command

from .models import (
    Sach,
    TacGia,
    TheLoai,
    NhaXuatBan,
    SachTacGia,
    SachTheLoai,
)


class BooksModelTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.nxb = NhaXuatBan.objects.create(
            ma_nha_xuat_ban="NXB01",
            ten_nha_xuat_ban="NXB Test"
        )

        cls.tac_gia = TacGia.objects.create(
            ma_tac_gia="TG01",
            ten_tac_gia="Tác giả Test"
        )

        cls.the_loai = TheLoai.objects.create(
            ma_the_loai="TL01",
            ten_the_loai="Công nghệ"
        )

        cls.sach = Sach.objects.create(
            ma_sach="S01",
            isbn="9780306406157",
            ten_sach="Sách kiểm thử",
            nam_xuat_ban=2024,
            gia_ban_hien_hanh=100000,
            nha_xuat_ban=cls.nxb
        )

        cls.sach.tac_gia.add(cls.tac_gia)
        cls.sach.the_loai.add(cls.the_loai)

    # TC-01
    def test_create_publisher(self):
        self.assertEqual(NhaXuatBan.objects.count(), 1)

    # TC-02
    def test_create_author(self):
        self.assertEqual(TacGia.objects.count(), 1)

    # TC-03
    def test_create_category(self):
        self.assertEqual(TheLoai.objects.count(), 1)

    # TC-04
    def test_create_book(self):
        sach = Sach.objects.get(ma_sach="S01")
        self.assertEqual(sach.ten_sach, "Sách kiểm thử")

    # TC-05
    def test_default_status(self):
        self.assertEqual(
            self.sach.trang_thai_kinh_doanh,
            "DANG_KINH_DOANH"
        )

        self.assertEqual(
            self.nxb.trang_thai_su_dung,
            "DANG_SU_DUNG"
        )

    # TC-06
    def test_duplicate_isbn(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Sach.objects.create(
                    ma_sach="S02",
                    isbn=self.sach.isbn,
                    ten_sach="Sách trùng ISBN",
                    nam_xuat_ban=2024,
                    gia_ban_hien_hanh=50000,
                    nha_xuat_ban=self.nxb
                )

    # TC-07
    def test_negative_price(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Sach.objects.filter(
                    pk=self.sach.pk
                ).update(
                    gia_ban_hien_hanh=-1000
                )

    # TC-08
    def test_book_author_relationship(self):
        self.assertIn(
            self.tac_gia,
            self.sach.tac_gia.all()
        )

    # TC-09
    def test_book_category_relationship(self):
        self.assertIn(
            self.the_loai,
            self.sach.the_loai.all()
        )

    # TC-10
    def test_protect_publisher(self):
        with self.assertRaises(ProtectedError):
            self.nxb.delete()

    # TC-11
    def test_update_book(self):
        self.sach.gia_ban_hien_hanh = 150000
        self.sach.save()
        self.sach.refresh_from_db()

        self.assertEqual(
            self.sach.gia_ban_hien_hanh,
            150000
        )

    # TC-12
    def test_duplicate_book_author(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SachTacGia.objects.create(
                    sach=self.sach,
                    tac_gia=self.tac_gia
                )


class SeedDataTests(TestCase):

    # TC-13
    def test_seed_data(self):
        call_command("seed_data")

        self.assertEqual(Sach.objects.count(), 2)
        self.assertEqual(TacGia.objects.count(), 2)
        self.assertEqual(TheLoai.objects.count(), 2)
        self.assertEqual(NhaXuatBan.objects.count(), 1)
        self.assertEqual(SachTacGia.objects.count(), 2)
        self.assertEqual(SachTheLoai.objects.count(), 2)

    # TC-14
    def test_seed_data_no_duplicates(self):
        call_command("seed_data")
        call_command("seed_data")

        self.assertEqual(Sach.objects.count(), 2)
        self.assertEqual(TacGia.objects.count(), 2)
        self.assertEqual(TheLoai.objects.count(), 2)
        self.assertEqual(NhaXuatBan.objects.count(), 1)
        self.assertEqual(SachTacGia.objects.count(), 2)
        self.assertEqual(SachTheLoai.objects.count(), 2)