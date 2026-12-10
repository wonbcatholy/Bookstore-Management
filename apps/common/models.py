from django.conf import settings
from django.db import models
class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=60)
    target = models.CharField(max_length=80)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: ordering = ["-created_at", "-id"]
    def __str__(self): return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} {self.target}"
