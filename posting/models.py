"""Account mappings: which account each kind of business movement uses.

The accountant changes these on the admin screen, without a developer.
Posting rules (posting/rules/*.py) ask for accounts by these keys only."""

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _


class MappingKey(models.TextChoices):
    CASH = "cash", _("Cash on hand")
    BANK = "bank", _("Bank")
    RECEIVABLES = "receivables", _("Customers (receivables)")
    VAT_INPUT = "vat_input", _("VAT input")
    VAT_OUTPUT = "vat_output", _("VAT output")
    INVENTORY_RAW = "inventory_raw", _("Raw materials inventory")
    INVENTORY_WIP = "inventory_wip", _("Work in progress")
    INVENTORY_FINISHED = "inventory_finished", _("Finished goods inventory")
    INVENTORY_OFFCUTS = "inventory_offcuts", _("Offcuts inventory")
    GRNI = "grni", _("Goods received not invoiced")
    PAYABLES = "payables", _("Suppliers (payables)")
    SUBCONTRACTORS = "subcontractors_payable", _("Subcontractors payable")
    RETENTION = "retention_payable", _("Retention payable")
    CUSTOMER_DEPOSITS = "customer_deposits", _("Customer deposits")
    REVENUE_SHOWROOM = "revenue_showroom", _("Showroom sales")
    REVENUE_MADE_TO_ORDER = "revenue_made_to_order", _("Made-to-order sales")
    REVENUE_PROJECTS = "revenue_projects", _("Project income")
    COGS = "cogs", _("Cost of goods sold")
    PROJECT_COSTS = "project_costs", _("Project costs")
    SCRAP = "manufacturing_scrap", _("Manufacturing scrap")
    COUNT_DIFFERENCES = "stock_count_differences", _("Stock count differences")
    LABOUR_APPLIED = "labour_applied", _("Labour applied to production")
    OVERHEAD_APPLIED = "overhead_applied", _("Overhead applied to production")
    OPENING_EQUITY = "opening_equity", _("Opening balances")
    STOCK_REVALUATION = "stock_revaluation", _("Stock cost corrections")
    SUPPLIES_FACTORY = "supplies_factory", _("Factory supplies used")
    SUPPLIES_ADMIN = "supplies_admin", _("Office and showroom supplies used")
    PURCHASE_DIFFERENCE = "purchase_price_difference", _("Purchase price differences")
    WITHHOLDING_TAX = "withholding_tax", _("Withholding tax payable")
    SUPPLIER_ADVANCES = "supplier_advances", _("Advances to suppliers")


# Starting mapping to the seeded chart of accounts.
DEFAULT_MAPPING = {
    MappingKey.CASH: "1101",
    MappingKey.BANK: "1102",
    MappingKey.RECEIVABLES: "1110",
    MappingKey.VAT_INPUT: "1120",
    MappingKey.VAT_OUTPUT: "2110",
    MappingKey.INVENTORY_RAW: "1140",
    MappingKey.INVENTORY_WIP: "1141",
    MappingKey.INVENTORY_FINISHED: "1142",
    MappingKey.INVENTORY_OFFCUTS: "1143",
    MappingKey.GRNI: "2102",
    MappingKey.PAYABLES: "2101",
    MappingKey.SUBCONTRACTORS: "2103",
    MappingKey.RETENTION: "2104",
    MappingKey.CUSTOMER_DEPOSITS: "2120",
    MappingKey.REVENUE_SHOWROOM: "4101",
    MappingKey.REVENUE_MADE_TO_ORDER: "4102",
    MappingKey.REVENUE_PROJECTS: "4103",
    MappingKey.COGS: "5101",
    MappingKey.PROJECT_COSTS: "5102",
    MappingKey.SCRAP: "5103",
    MappingKey.COUNT_DIFFERENCES: "5104",
    MappingKey.LABOUR_APPLIED: "5203",
    MappingKey.OVERHEAD_APPLIED: "5204",
    MappingKey.OPENING_EQUITY: "3103",
    MappingKey.STOCK_REVALUATION: "5105",
    MappingKey.SUPPLIES_FACTORY: "5205",
    MappingKey.SUPPLIES_ADMIN: "5305",
    MappingKey.PURCHASE_DIFFERENCE: "5106",
    MappingKey.WITHHOLDING_TAX: "2111",
    MappingKey.SUPPLIER_ADVANCES: "1130",
}


# Accounts that are compared with the documents behind them. Once used they stay,
# or the documents and their entries would sit in different accounts.
COMPARED = {MappingKey.INVENTORY_RAW, MappingKey.INVENTORY_WIP, MappingKey.INVENTORY_FINISHED, MappingKey.INVENTORY_OFFCUTS,
            MappingKey.GRNI, MappingKey.PAYABLES, MappingKey.SUPPLIER_ADVANCES}


class AccountMapping(models.Model):
    key = models.CharField(_("movement"), max_length=40, choices=MappingKey.choices, unique=True)
    account = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, verbose_name=_("account"))

    class Meta:
        ordering = ["key"]
        verbose_name = _("account mapping")
        verbose_name_plural = _("account mappings")

    def __str__(self):
        return f"{self.get_key_display()} → {self.account}"

    def clean(self):
        if self.account_id and self.account.is_group:
            raise ValidationError({"account": _("Choose a detail account, not a group account.")})
        before = AccountMapping.objects.select_related("account").filter(pk=self.pk).first() if self.pk and self.account_id else None
        if before and before.key in COMPARED and before.account_id != self.account_id:
            for account in (before.account, self.account):
                if account.lines.exists():
                    raise ValidationError({"account": _("Account %(acc)s already has entries, so this mapping cannot change. "
                                                        "You can still change the name of the account.") % {"acc": account.code}})
