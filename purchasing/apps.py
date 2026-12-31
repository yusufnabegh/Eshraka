from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class PurchasingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "purchasing"
    verbose_name = _("Purchasing")

    def ready(self):
        from core import audit
        from features.registry import register

        from . import home, reports, steps, tiles  # noqa: F401  (each registers itself)
        from .models import (InvoiceFile, PurchaseOrder, PurchaseRequest, Receipt, Supplier, SupplierDeposit, SupplierInvoice, SupplierPayment)

        register("purchasing", "المشتريات", "Purchasing")
        audit.track(Supplier, PurchaseRequest, PurchaseOrder, Receipt, SupplierInvoice, InvoiceFile, SupplierPayment, SupplierDeposit)
