from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class LedgerConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ledger"
    verbose_name = _("Accounts (ledger)")

    def ready(self):
        from core import audit

        from . import tiles  # noqa: F401  (registers itself)
        from .models import Account, FiscalPeriod, JournalEntry

        audit.track(Account, FiscalPeriod, JournalEntry)
