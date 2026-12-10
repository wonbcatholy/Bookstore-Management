"""Tự tạo bản ghi tồn kho (= 0) khi thêm sách mới – ERD: mỗi sách có đúng một tồn kho."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.books.models import Sach

from .models import TonKho


@receiver(post_save, sender=Sach, dispatch_uid="inventory_create_ton_kho_for_new_book")
def tao_ton_kho_cho_sach_moi(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        TonKho.objects.get_or_create(sach=instance)
