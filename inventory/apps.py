from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class InventoryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "inventory"
    verbose_name = _("Inventory")

    def ready(self):
        from core import audit
        from features.registry import register

        from . import home, reports, steps, tiles  # noqa: F401  (each registers itself)
        from .models import STOCK_SCREENS, StockCount

        register("inventory", "المخازن", "Inventory")
        audit.track(StockCount, *STOCK_SCREENS)
