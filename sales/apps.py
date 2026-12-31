from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class SalesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "sales"
    verbose_name = _("Sales")

    def ready(self):
        from core import audit
        from features.registry import register

        from . import tiles  # noqa: F401  (registers itself)
        from .models import Customer

        register("sales", "المبيعات", "Sales")
        audit.track(Customer)
