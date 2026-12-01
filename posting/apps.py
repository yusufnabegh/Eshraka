import importlib

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _

RULE_MODULES = ["purchasing", "stock", "manufacturing", "sales", "projects", "subcontracting"]


class PostingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "posting"
    verbose_name = _("Finance posting layer")

    def ready(self):
        for name in RULE_MODULES:
            importlib.import_module(f"posting.rules.{name}")
        from core import audit

        from .models import AccountMapping

        audit.track(AccountMapping)
