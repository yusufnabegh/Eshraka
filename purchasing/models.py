"""Purchasing: request, order, receipt, supplier invoice, payment.

Quantities on these documents are in the purchase unit (for example boxes); the
item card says how many stock units one purchase unit holds. Only
purchasing/services.py moves stock, posts to finance or fills in the totals.
"""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from core.documents import Document, DocumentLine, Status
from core.models import CompanySettings, CostCenter, Warehouse
from core.numbering import Numbered
from inventory.models import COST, HOLDS_STOCK, MONEY, QTY, GoodsReceipt
from materials.models import Material

ZERO = Decimal("0")
POSITIVE = [MinValueValidator(Decimal("0.0001"))]
NOT_NEGATIVE = [MinValueValidator(ZERO)]


class Supplier(Numbered):
    """Nothing can be ordered from, or paid to, a supplier the accountant has
    not approved. Changing the name, tax number or bank account needs approval
    again, so payments cannot be quietly redirected."""

    RANGE = "supplier"
    GUARDED = ("name_ar", "tax_number", "bank_account")

    class Kind(models.TextChoices):
        LOCAL = "local", _("Local supplier")
        FOREIGN = "foreign", _("Foreign supplier")
        SERVICE = "service", _("Service supplier or subcontractor")

    kind = models.CharField(_("supplier type"), max_length=10, choices=Kind.choices, default=Kind.LOCAL)
    tax_number = models.CharField(_("tax registration number"), max_length=50, blank=True)
    phone = models.CharField(_("phone"), max_length=50, blank=True)
    address = models.CharField(_("address"), max_length=300, blank=True)
    bank_account = models.CharField(_("bank account"), max_length=100, blank=True)
    payment_days = models.PositiveSmallIntegerField(_("days to pay"), default=30, validators=[MaxValueValidator(365)])
    notes = models.TextField(_("notes"), blank=True)
    approved = models.BooleanField(_("approved"), default=False, editable=False)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+",
                                    editable=False, verbose_name=_("approved by"))
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+",
                                   editable=False, verbose_name=_("last changed by"))

    class Meta(Numbered.Meta):
        verbose_name = _("supplier")
        verbose_name_plural = _("1. Suppliers")
        permissions = [("approve_supplier", _("Can approve suppliers"))]

    def range_key(self):
        return self.kind, None

    def save(self, *args, **kwargs):
        if self.pk and self.approved:
            before = Supplier.objects.filter(pk=self.pk, approved=True).values(*self.GUARDED).first()
            if before and any(before[name] != getattr(self, name) for name in self.GUARDED):
                self.approved, self.approved_by = False, None
        super().save(*args, **kwargs)


class PurchaseDocument(Document):
    MODULE = "purchasing"

    class Meta(Document.Meta):
        abstract = True


class PurchaseRequest(PurchaseDocument):
    PREFIX = "REQ"

    for_stock = models.BooleanField(_("for the store"), default=False,
                                    help_text=_("Tick to refill the store. Otherwise choose who needs the items."))
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                    limit_choices_to={"active": True},
                                    verbose_name=_("job order, project or cost centre"))
    needed_by = models.DateField(_("needed by"), null=True, blank=True)
    estimated_total = models.DecimalField(_("estimated value"), **MONEY, default=ZERO, editable=False)
    approval_level = models.CharField(max_length=12, blank=True, editable=False)

    class Meta(PurchaseDocument.Meta):
        verbose_name = _("purchase request")
        verbose_name_plural = _("2. Purchase requests")
        permissions = [("approve_up_to_first_limit", _("Can approve purchases up to the first limit")),
                       ("approve_up_to_second_limit", _("Can approve purchases up to the second limit")),
                       ("approve_any_amount", _("Can approve purchases of any amount")),
                       ("reverse_purchasing", _("Can reverse purchasing documents"))]


class RequestLine(DocumentLine):
    document = models.ForeignKey(PurchaseRequest, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="+", limit_choices_to={"active": True},
                             verbose_name=_("item"))
    quantity = models.DecimalField(_("quantity"), **QTY, validators=POSITIVE)
    comment = models.CharField(_("comment"), max_length=200, blank=True)
    estimated_price = models.DecimalField(_("estimated price"), **COST, null=True, editable=False)

    class Meta(DocumentLine.Meta):
        verbose_name = _("line")
        verbose_name_plural = _("lines")

    def __str__(self):
        return f"{self.item.code} x {self.quantity.normalize():f}"

    @property
    def ordered(self):
        return self.order_lines.filter(document__status__in=OPEN_ORDER).aggregate(q=models.Sum("quantity"))["q"] or ZERO


OPEN_ORDER = [Status.SUBMITTED, Status.APPROVED, Status.CLOSED]


def standard_vat():
    return CompanySettings.load().vat_rate


class PurchaseOrder(PurchaseDocument):
    PREFIX = "PO"

    supplier = models.ForeignKey(Supplier, null=True, on_delete=models.PROTECT, related_name="orders",
                                 limit_choices_to={"active": True, "approved": True}, verbose_name=_("supplier"))
    warehouse = models.ForeignKey(Warehouse, null=True, on_delete=models.PROTECT, related_name="+",
                                  limit_choices_to=HOLDS_STOCK, verbose_name=_("deliver to warehouse"))
    deliver_by = models.DateField(_("deliver by"), null=True, blank=True)
    vat_rate = models.DecimalField(_("VAT %"), max_digits=5, decimal_places=2, default=standard_vat,
                                   validators=[*NOT_NEGATIVE, MaxValueValidator(100)],
                                   help_text=_("0 when the supplier is not registered for VAT."))
    deposit_percent = models.DecimalField(_("deposit agreed %"), max_digits=5, decimal_places=2, default=ZERO,
                                          validators=[*NOT_NEGATIVE, MaxValueValidator(100)],
                                          help_text=_("Part of the total with VAT paid before the goods arrive. 0 if none."))
    net_total = models.DecimalField(_("total before VAT"), **MONEY, default=ZERO, editable=False)
    store_receipt = models.OneToOneField(GoodsReceipt, null=True, on_delete=models.PROTECT, related_name="purchase_order",
                                         editable=False, verbose_name=_("goods receipt without an order"))

    class Meta(PurchaseDocument.Meta):
        verbose_name = _("purchase order")
        verbose_name_plural = _("3. Purchase orders")
        permissions = [("confirm_purchaseorder", _("Can confirm purchase orders"))]

    @property
    def with_vat(self):
        return (self.net_total * (100 + self.vat_rate) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


class OrderLine(DocumentLine):
    document = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="+", limit_choices_to={"active": True},
                             verbose_name=_("item"))
    quantity = models.DecimalField(_("quantity"), **QTY, validators=POSITIVE)
    unit_price = models.DecimalField(_("price per unit, before VAT"), **COST, null=True, blank=True, validators=NOT_NEGATIVE)
    price_reason = models.CharField(_("reason for a higher price"), max_length=200, blank=True)
    request_line = models.ForeignKey(RequestLine, null=True, on_delete=models.PROTECT, related_name="order_lines", editable=False)
    # Set when the order is confirmed: a later change to the item card does not touch this order.
    factor = models.DecimalField(max_digits=12, decimal_places=4, default=1, editable=False)
    received_quantity = models.DecimalField(_("received"), **QTY, default=ZERO, editable=False)
    received_value = models.DecimalField(**MONEY, default=ZERO, editable=False)
    invoiced_quantity = models.DecimalField(_("invoiced"), **QTY, default=ZERO, editable=False)
    invoiced_value = models.DecimalField(**MONEY, default=ZERO, editable=False)

    class Meta(DocumentLine.Meta):
        verbose_name = _("line")
        verbose_name_plural = _("lines")

    def __str__(self):
        return str(self.item)

    @property
    def to_receive(self):
        return max(self.quantity - self.received_quantity, ZERO)


class Receipt(PurchaseDocument):
    PREFIX = "RCV"

    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="receipts", editable=False,
                              verbose_name=_("purchase order"))
    delivery_note = models.CharField(_("supplier's delivery note number"), max_length=60, blank=True)
    total_value = models.DecimalField(_("total value"), **MONEY, default=ZERO, editable=False)

    class Meta(PurchaseDocument.Meta):
        verbose_name = _("receipt against an order")
        verbose_name_plural = _("4. Receipts against orders")
        permissions = [("post_receipt", _("Can post receipts against orders"))]


class ReceiptLine(DocumentLine):
    document = models.ForeignKey(Receipt, on_delete=models.CASCADE, related_name="lines")
    order_line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="+", editable=False, verbose_name=_("item"))
    quantity = models.DecimalField(_("counted quantity"), **QTY, null=True, validators=NOT_NEGATIVE)
    comment = models.CharField(_("comment"), max_length=200, blank=True)
    value = models.DecimalField(_("value"), **MONEY, default=ZERO, editable=False)

    class Meta(DocumentLine.Meta):
        verbose_name = _("line")
        verbose_name_plural = _("lines")

    def __str__(self):
        return self.order_line.item.code


class SupplierInvoice(PurchaseDocument):
    PREFIX = "PINV"
    LIVE = [Status.SUBMITTED, Status.APPROVED, Status.POSTED]

    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="invoices", editable=False,
                              verbose_name=_("purchase order"))
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="invoices", editable=False,
                                 verbose_name=_("supplier"))
    supplier_number = models.CharField(_("supplier's invoice number"), max_length=60, blank=True)
    due_date = models.DateField(_("due date"), null=True, blank=True)
    extra_cost = models.DecimalField(_("transport, customs and loading, before VAT"), **MONEY, default=ZERO, validators=NOT_NEGATIVE,
                                     help_text=_("Spread over the items by value, so the stock carries its full cost."))
    vat = models.DecimalField(_("VAT on the invoice"), **MONEY, default=ZERO, validators=NOT_NEGATIVE)
    paper_total = models.DecimalField(_("total written on the paper invoice"), **MONEY, null=True, validators=NOT_NEGATIVE)
    total = models.DecimalField(_("total"), **MONEY, default=ZERO, editable=False)
    paid = models.DecimalField(_("paid"), **MONEY, default=ZERO, editable=False)   # deposits taken off are included
    deposit_used = models.DecimalField(_("deposit taken off"), **MONEY, default=ZERO, editable=False)

    class Meta(PurchaseDocument.Meta):
        verbose_name = _("supplier invoice")
        verbose_name_plural = _("5. Supplier invoices")
        permissions = [("post_supplierinvoice", _("Can post supplier invoices")),
                       ("accept_difference", _("Can explain and accept invoice differences"))]
        constraints = [
            models.UniqueConstraint(fields=["supplier", "supplier_number"], name="supplier_invoice_entered_once",
                                    condition=Q(status__in=["submitted", "approved", "posted"])),
            models.CheckConstraint(condition=Q(paid__gte=0) & Q(paid__lte=models.F("total")), name="invoice_never_overpaid"),
        ]

    @property
    def open_amount(self):
        return self.total - self.paid if self.status == Status.POSTED else ZERO

    def save(self, *args, **kwargs):
        self.supplier_number = self.supplier_number.strip()
        if self.due_date is None and self.supplier_id:
            self.due_date = self.date + timedelta(days=self.supplier.payment_days)
        super().save(*args, **kwargs)

    def clean(self):
        if self.due_date and self.date and self.due_date < self.date:
            raise ValidationError({"due_date": _("The due date is before the invoice date.")})


class InvoiceLine(DocumentLine):
    document = models.ForeignKey(SupplierInvoice, on_delete=models.CASCADE, related_name="lines")
    order_line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="+", editable=False, verbose_name=_("item"))
    quantity = models.DecimalField(_("quantity"), **QTY, validators=NOT_NEGATIVE)
    unit_price = models.DecimalField(_("price per unit, before VAT"), **COST, validators=NOT_NEGATIVE)
    cleared_value = models.DecimalField(**MONEY, default=ZERO, editable=False)   # receipt value this line settles

    class Meta(DocumentLine.Meta):
        verbose_name = _("line")
        verbose_name_plural = _("lines")

    def __str__(self):
        return self.order_line.item.code


class InvoiceFile(models.Model):
    """Photo or PDF of the paper invoice. Kept in the database, so the daily
    backup includes it and only people who may see invoices can open it."""

    invoice = models.ForeignKey(SupplierInvoice, on_delete=models.PROTECT, related_name="files")
    name = models.CharField(max_length=200)
    content_type = models.CharField(max_length=50)
    content = models.BinaryField()
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        verbose_name = _("invoice photo")
        verbose_name_plural = _("invoice photos")

    def __str__(self):
        return f"{self.invoice} {self.name}"


class SupplierPayment(PurchaseDocument):
    PREFIX = "PAY"

    class Method(models.TextChoices):
        BANK = "bank", _("Bank")
        CASH = "cash", _("Cash")

    supplier = models.ForeignKey(Supplier, null=True, on_delete=models.PROTECT, related_name="payments",
                                 verbose_name=_("supplier"))
    method = models.CharField(_("paid from"), max_length=5, choices=Method.choices, default=Method.BANK)
    reference = models.CharField(_("transfer or cheque number"), max_length=60, blank=True)
    withheld = models.DecimalField(_("withholding tax kept back"), **MONEY, default=ZERO, validators=NOT_NEGATIVE,
                                   help_text=_("Tax kept from the supplier and paid to the tax authority. 0 if none."))
    total = models.DecimalField(_("total settled"), **MONEY, default=ZERO, editable=False)

    class Meta(PurchaseDocument.Meta):
        verbose_name = _("supplier payment")
        verbose_name_plural = _("6. Supplier payments")
        permissions = [("post_supplierpayment", _("Can post supplier payments")),
                       ("approve_supplierpayment", _("Can approve large supplier payments"))]


class SupplierDeposit(PurchaseDocument):
    """Money paid on an order before its invoice. The next invoice of the same
    order takes it off by itself; what is never used is returned by the supplier."""

    PREFIX = "DEP"
    Method = SupplierPayment.Method

    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="deposits", editable=False,
                              verbose_name=_("purchase order"))
    method = models.CharField(_("paid from"), max_length=5, choices=Method.choices, default=Method.BANK)
    reference = models.CharField(_("transfer or cheque number"), max_length=60, blank=True)
    amount = models.DecimalField(_("amount"), **MONEY, validators=[MinValueValidator(Decimal("0.01"))])
    used = models.DecimalField(_("taken off invoices"), **MONEY, default=ZERO, editable=False)
    returned = models.DecimalField(_("returned by the supplier"), **MONEY, default=ZERO, editable=False)
    returns = models.PositiveSmallIntegerField(default=0, editable=False)   # gives every return its own entry number

    class Meta(PurchaseDocument.Meta):
        verbose_name = _("supplier deposit")
        verbose_name_plural = _("7. Supplier deposits")
        permissions = [("post_supplierdeposit", _("Can post supplier deposits"))]
        constraints = [models.CheckConstraint(condition=Q(used__gte=0) & Q(returned__gte=0) & Q(
            amount__gte=models.F("used") + models.F("returned")), name="deposit_never_overused")]

    @property
    def open_amount(self):
        return self.amount - self.used - self.returned if self.status == Status.POSTED else ZERO


class DepositUse(models.Model):
    """Which invoice took how much of which deposit. Written only by services."""

    deposit = models.ForeignKey(SupplierDeposit, on_delete=models.PROTECT, related_name="uses")
    invoice = models.ForeignKey(SupplierInvoice, on_delete=models.PROTECT, related_name="deposit_uses")
    amount = models.DecimalField(**MONEY)


class PaymentLine(DocumentLine):
    document = models.ForeignKey(SupplierPayment, on_delete=models.CASCADE, related_name="lines")
    invoice = models.ForeignKey(SupplierInvoice, on_delete=models.PROTECT, related_name="payment_lines",
                                limit_choices_to={"status": "posted"}, verbose_name=_("supplier invoice"))
    amount = models.DecimalField(_("amount"), **MONEY, validators=[MinValueValidator(Decimal("0.01"))])

    class Meta(DocumentLine.Meta):
        verbose_name = _("invoice paid")
        verbose_name_plural = _("invoices paid")

    def __str__(self):
        return str(self.invoice)
