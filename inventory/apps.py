from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class InventoryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "inventory"
    verbose_name = _("Inventory")

    def ready(self):
        from core import audit, guards
        from core.models import CostCenter, Warehouse
        from features.registry import register

        from . import home, reports, steps, tiles  # noqa: F401  (each registers itself)
        from materials.models import Material

        from .models import STOCK_SCREENS, StockCount

        register("inventory", "المخازن", "Inventory")
        guards.register(Warehouse, "kind", lambda w: w.moves.exists(),
                        _("Stock has already moved in this warehouse, so its kind cannot change. Add a new warehouse and transfer the stock."))
        guards.register(CostCenter, "kind", lambda c: c.materials.exists(),
                        _("Material was already issued here, so the kind cannot change. Close this one and add a new one."))
        # An assumed unit from the old Excel may still be corrected.
        guards.register(Material, "unit", lambda m: m.unit_id and not m.unit_assumed and m.moves.exists(),
                        _("This item already has stock movements in its confirmed unit, so the unit cannot change. Add a new item instead."))
        audit.track(StockCount, *STOCK_SCREENS)
