"""Shared models used across multiple bookstore modules."""

import json
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=60)
    target = models.CharField(max_length=80)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: ordering = ["-created_at", "-id"]
    def __str__(self): return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} {self.target}"


def generate_audit_log_id() -> str:
    """Return a unique primary key for ``NhatKyThaoTac`` rows."""
    return f"NK{uuid.uuid4().hex.upper()}"


def _serialize_audit_payload(payload) -> str | None:
    if payload is None:
        return None
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


class NhatKyThaoTac(models.Model):
    """Polymorphic audit log recording sensitive business actions (ERD v0.2)."""

    ma_nhat_ky = models.CharField(
        max_length=64,
        primary_key=True,
        default=generate_audit_log_id,
        editable=False,
    )
    thoi_diem = models.DateTimeField(default=timezone.now)
    loai_doi_tuong = models.CharField(max_length=255)
    ma_doi_tuong = models.CharField(max_length=64)
    hanh_dong = models.CharField(max_length=255)
    ly_do = models.CharField(max_length=255, null=True, blank=True)
    du_lieu_truoc = models.TextField(null=True, blank=True)
    du_lieu_sau = models.TextField(null=True, blank=True)
    tai_khoan = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        db_column="ma_tai_khoan",
        related_name="nhat_ky_thao_tac",
    )

    class Meta:
        db_table = "nhat_ky_thao_tac"
        ordering = ("-thoi_diem", "-ma_nhat_ky")
        verbose_name = "Nhật ký thao tác"
        verbose_name_plural = "Nhật ký thao tác"

    def __str__(self) -> str:
        return (
            f"{self.ma_nhat_ky} - {self.hanh_dong} "
            f"({self.loai_doi_tuong}:{self.ma_doi_tuong})"
        )


def record_audit_log(
    *,
    loai_doi_tuong: str,
    ma_doi_tuong: str,
    hanh_dong: str,
    tai_khoan,
    ly_do: str | None = None,
    du_lieu_truoc=None,
    du_lieu_sau=None,
    thoi_diem=None,
) -> NhatKyThaoTac:
    """Create and persist a single ``NhatKyThaoTac`` entry."""
    return NhatKyThaoTac.objects.create(
        thoi_diem=timezone.now() if thoi_diem is None else thoi_diem,
        loai_doi_tuong=loai_doi_tuong,
        ma_doi_tuong=ma_doi_tuong,
        hanh_dong=hanh_dong,
        ly_do=ly_do,
        du_lieu_truoc=_serialize_audit_payload(du_lieu_truoc),
        du_lieu_sau=_serialize_audit_payload(du_lieu_sau),
        tai_khoan=tai_khoan,
    )
