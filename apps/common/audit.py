from .models import AuditLog
def log(actor, action, target, detail=""):
    AuditLog.objects.create(actor=actor if getattr(actor, "pk", None) else None, action=action, target=target, detail=detail)
