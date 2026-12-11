from django.apps import AppConfig


class InventoryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.inventory"
    verbose_name = "Tồn kho"

    def ready(self):
        from . import signals  # noqa: F401
        from . import supplier_services  # noqa: F401
