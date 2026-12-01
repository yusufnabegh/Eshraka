from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"
    verbose_name = _("Core and settings")

    def ready(self):
        from . import audit, passwords
        from .models import CompanySettings, CostCenter, ItemGroup, UnitOfMeasure, Warehouse

        audit.track(CompanySettings, CostCenter, Warehouse, UnitOfMeasure, ItemGroup)
        passwords.connect()
