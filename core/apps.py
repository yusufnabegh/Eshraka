from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"
    verbose_name = _("Core and settings")

    def ready(self):
        from django.urls import reverse

        from . import audit, home, passwords, tiles  # noqa: F401  (tiles registers itself)
        from .models import CompanySettings, CostCenter, ItemGroup, UnitOfMeasure, Warehouse
        from .numbering import NumberRange

        audit.track(CompanySettings, CostCenter, Warehouse, UnitOfMeasure, ItemGroup, NumberRange)
        passwords.connect()
        home.register(home.Alert(
            "number-ranges", _("Number ranges that are almost full"), "core.change_numberrange", "",
            lambda user: (sum(r.nearly_full for r in NumberRange.objects.all()), reverse("admin:core_numberrange_changelist"))))
