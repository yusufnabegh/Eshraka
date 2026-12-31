"""Customers. Quotations, sales orders and invoices come with the sales phase."""

from django.db import models
from django.utils.translation import gettext_lazy as _

from core.numbering import Numbered


class Customer(Numbered):
    RANGE = "customer"

    class Kind(models.TextChoices):
        PERSON = "person", _("Person")
        COMPANY = "company", _("Company or organisation")

    kind = models.CharField(_("customer type"), max_length=10, choices=Kind.choices, default=Kind.PERSON)
    phone = models.CharField(_("phone"), max_length=50, blank=True)
    address = models.CharField(_("address"), max_length=300, blank=True)
    tax_number = models.CharField(_("tax registration number"), max_length=50, blank=True)
    notes = models.TextField(_("notes"), blank=True)

    class Meta(Numbered.Meta):
        verbose_name = _("customer")
        verbose_name_plural = _("1. Customers")

    def range_key(self):
        return self.kind, None
