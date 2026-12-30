"""Stock: what is where, what it is worth, and every movement that changed it.

StockBalance is the current quantity and value of an item in a warehouse
(moving average cost). StockMove is the permanent history behind it.
CostObjectMaterial follows material after it leaves the store: what a job
order, project or cost centre received, returned, kept as offcuts or scrapped.
None of the three is ever edited by hand; only inventory/services.py writes them.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from core.documents import Document, DocumentLine
from core.models import CostCenter, Warehouse
from materials.models import Material

QTY = {"max_digits": 18, "decimal_places": 4}
MONEY = {"max_digits": 18, "decimal_places": 2}
COST = {"max_digits": 18, "decimal_places": 4}
ZERO = Decimal("0")

# Which stock account a warehouse belongs to (posting mapping keys). Work in
# progress and project sites hold no stock of their own: that value lives on the
# job order or project.
STOCK_ACCOUNT = {
    Warehouse.Kind.RAW: "inventory_raw",
    Warehouse.Kind.FINISHED: "inventory_finished",
    Warehouse.Kind.SHOWROOM: "inventory_finished",
    Warehouse.Kind.SCRAP: "inventory_offcuts",
}
HOLDS_STOCK = {"active": True, "kind__in": list(STOCK_ACCOUNT)}


class Permanent(models.Model):
    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError(_("Stock history cannot be changed. Reverse the document instead."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("Stock history cannot be changed. Reverse the document instead."))


class StockBalance(models.Model):
    item = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="balances", verbose_name=_("item"))
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="balances", verbose_name=_("warehouse"))
    quantity = models.DecimalField(_("quantity"), **QTY, default=ZERO)
    value = models.DecimalField(_("value"), **MONEY, default=ZERO)

    class Meta:
        ordering = ["item__code", "warehouse__code"]
        verbose_name = _("stock balance")
        verbose_name_plural = _("stock balances")
        constraints = [
            models.UniqueConstraint(fields=["item", "warehouse"], name="one_balance_per_item_and_warehouse"),
            models.CheckConstraint(condition=Q(quantity__gte=0), name="stock_never_negative"),
            models.CheckConstraint(condition=Q(value__gte=0), name="stock_value_never_negative"),
            models.CheckConstraint(condition=Q(quantity__gt=0) | Q(value=0), name="no_value_without_stock"),
        ]
        permissions = [("view_stock_value", _("Can see stock values and costs")),
                       ("reverse_stock", _("Can reverse stock documents"))]

    def __str__(self):
        return f"{self.item.code} @ {self.warehouse.code}"

    @property
    def average_cost(self):
        return (self.value / self.quantity).quantize(Decimal("0.0001")) if self.quantity else ZERO


class StockMove(Permanent):
    item = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="moves", verbose_name=_("item"))
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="moves", verbose_name=_("warehouse"))
    date = models.DateField(_("date"), db_index=True)
    quantity = models.DecimalField(_("quantity"), **QTY)   # + in, - out
    value = models.DecimalField(_("value"), **MONEY)
    kind = models.CharField(_("kind"), max_length=20)
    document = models.CharField(_("document"), max_length=30, db_index=True)
    cost_center = models.ForeignKey(CostCenter, null=True, on_delete=models.PROTECT, related_name="+",
                                    verbose_name=_("job order, project or cost centre"))
    balance_quantity = models.DecimalField(_("balance after"), **QTY)
    balance_value = models.DecimalField(_("value after"), **MONEY)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["item", "warehouse", "id"])]


class CostObjectMaterial(Permanent):
    class Kind(models.TextChoices):
        ISSUED = "issued", _("Issued")
        RETURNED = "returned", _("Returned to store")
        OFFCUT = "offcut", _("Kept as offcuts")
        SCRAP = "scrap", _("Scrapped")
        USED = "used", _("Used in finished pieces")

    cost_center = models.ForeignKey(CostCenter, on_delete=models.PROTECT, related_name="materials")
    item = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="+")
    date = models.DateField()
    kind = models.CharField(max_length=10, choices=Kind.choices)
    # Signed: issued is +, everything that takes material away again is -.
    quantity = models.DecimalField(**QTY)
    value = models.DecimalField(**MONEY)
    document = models.CharField(max_length=30, db_index=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["cost_center", "item"])]


class StockDocument(Document):
    """One table for all store documents; each type has its own screen (the proxy
    models below), so people see only the few fields their task needs."""

    MODULE = "inventory"

    class Type(models.TextChoices):
        OPENING = "OPN", _("Opening stock")
        RECEIPT = "GRN", _("Goods receipt")
        ISSUE = "ISS", _("Material issue")
        RETURN = "RET", _("Return to store")
        OFFCUT = "OFC", _("Offcut return")
        SCRAP = "SCR", _("Scrap note")
        TRANSFER = "TRF", _("Transfer")
        REVALUE = "RVL", _("Cost correction")

    type = models.CharField(_("type"), max_length=3, choices=Type.choices, editable=False)
    warehouse = models.ForeignKey(Warehouse, null=True, on_delete=models.PROTECT, related_name="+",
                                  limit_choices_to=HOLDS_STOCK, verbose_name=_("warehouse"))
    to_warehouse = models.ForeignKey(Warehouse, null=True, on_delete=models.PROTECT, related_name="+",
                                     limit_choices_to=HOLDS_STOCK, verbose_name=_("to warehouse"))
    cost_center = models.ForeignKey(CostCenter, null=True, on_delete=models.PROTECT, related_name="+",
                                    limit_choices_to={"active": True},
                                    verbose_name=_("job order, project or cost centre"))
    party = models.CharField(_("supplier"), max_length=200, blank=True)
    paper_number = models.CharField(_("paper document number"), max_length=60, blank=True)
    reason = models.CharField(_("reason"), max_length=300, blank=True)
    is_opening_price = models.BooleanField(
        _("this is the missing price of opening stock"), default=False,
        help_text=_("Tick when the item was loaded as opening stock without a price. The value then goes to opening "
                    "balances and does not count as a gain."))
    total_value = models.DecimalField(_("total value"), **MONEY, default=ZERO, editable=False)

    TYPE = None

    class Meta(Document.Meta):
        verbose_name = _("stock document")
        verbose_name_plural = _("stock documents")

    def number_prefix(self):
        return self.type

    def save(self, *args, **kwargs):
        if self.TYPE:
            self.type = self.TYPE
        super().save(*args, **kwargs)

    def clean(self):
        if self.type == self.Type.TRANSFER or self.TYPE == self.Type.TRANSFER:
            if self.warehouse_id and self.warehouse_id == self.to_warehouse_id:
                raise ValidationError({"to_warehouse": _("Choose a different warehouse.")})


class ScrapReason(models.TextChoices):
    CUTTING = "cutting", _("Cutting error")
    DEFECT = "defect", _("Material defect")
    DESIGN = "design", _("Design change")
    NORMAL = "normal", _("Normal cutting waste")


class StockLine(DocumentLine):
    document = models.ForeignKey(StockDocument, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="+", limit_choices_to={"active": True},
                             verbose_name=_("item"))
    quantity = models.DecimalField(_("quantity"), **QTY, default=ZERO, validators=[MinValueValidator(ZERO)])
    unit_cost = models.DecimalField(_("cost per unit (EGP)"), **COST, null=True, blank=True,
                                    validators=[MinValueValidator(ZERO)])
    piece_size = models.CharField(_("piece size"), max_length=60, blank=True, help_text=_("For example 120 x 60 cm"))
    grade = models.CharField(_("grade"), max_length=1, blank=True,
                             choices=[("A", _("A: clean")), ("B", _("B: small marks")), ("C", _("C: hidden parts only"))])
    scrap_reason = models.CharField(_("scrap reason"), max_length=10, blank=True, choices=ScrapReason.choices)
    value = models.DecimalField(_("value"), **MONEY, null=True, editable=False)

    class Meta(DocumentLine.Meta):
        verbose_name = _("line")
        verbose_name_plural = _("lines")

    def __str__(self):
        return f"{self.item.code} x {self.quantity:f}"


def _typed(document_type):
    class Manager(models.Manager):
        def get_queryset(self):
            return super().get_queryset().filter(type=document_type)

    return Manager()


class OpeningStock(StockDocument):
    TYPE = StockDocument.Type.OPENING
    objects = _typed(TYPE)

    class Meta:
        proxy = True
        ordering = ["-date", "-id"]
        verbose_name = _("opening stock")
        verbose_name_plural = _("1. Opening stock")
        permissions = [("post_openingstock", _("Can post opening stock"))]


class GoodsReceipt(StockDocument):
    TYPE = StockDocument.Type.RECEIPT
    objects = _typed(TYPE)

    class Meta:
        proxy = True
        ordering = ["-date", "-id"]
        verbose_name = _("goods receipt")
        verbose_name_plural = _("2. Goods receipts")
        permissions = [("post_goodsreceipt", _("Can price and post goods receipts"))]


class MaterialIssue(StockDocument):
    TYPE = StockDocument.Type.ISSUE
    objects = _typed(TYPE)

    class Meta:
        proxy = True
        ordering = ["-date", "-id"]
        verbose_name = _("material issue")
        verbose_name_plural = _("3. Material issues")
        permissions = [("post_materialissue", _("Can post material issues")),
                       ("approve_materialissue", _("Can approve material issues over the plan"))]


class MaterialReturn(StockDocument):
    TYPE = StockDocument.Type.RETURN
    objects = _typed(TYPE)

    class Meta:
        proxy = True
        ordering = ["-date", "-id"]
        verbose_name = _("return to store")
        verbose_name_plural = _("4. Returns to store")
        permissions = [("post_materialreturn", _("Can post returns to store"))]


class OffcutReturn(StockDocument):
    TYPE = StockDocument.Type.OFFCUT
    objects = _typed(TYPE)

    class Meta:
        proxy = True
        ordering = ["-date", "-id"]
        verbose_name = _("offcut return")
        verbose_name_plural = _("5. Offcut returns")
        permissions = [("post_offcutreturn", _("Can post offcut returns"))]


class ScrapNote(StockDocument):
    TYPE = StockDocument.Type.SCRAP
    objects = _typed(TYPE)

    class Meta:
        proxy = True
        ordering = ["-date", "-id"]
        verbose_name = _("scrap note")
        verbose_name_plural = _("6. Scrap notes")
        permissions = [("post_scrapnote", _("Can approve and post scrap notes"))]


class StockTransfer(StockDocument):
    TYPE = StockDocument.Type.TRANSFER
    objects = _typed(TYPE)

    class Meta:
        proxy = True
        ordering = ["-date", "-id"]
        verbose_name = _("transfer")
        verbose_name_plural = _("7. Transfers")
        permissions = [("post_stocktransfer", _("Can post transfers"))]


class CostCorrection(StockDocument):
    """Gives stock its right value, for example when a missing price is found."""

    TYPE = StockDocument.Type.REVALUE
    objects = _typed(TYPE)

    class Meta:
        proxy = True
        ordering = ["-date", "-id"]
        verbose_name = _("cost correction")
        verbose_name_plural = _("9. Cost corrections")
        permissions = [("post_costcorrection", _("Can approve and post cost corrections"))]


STOCK_SCREENS = [OpeningStock, GoodsReceipt, MaterialIssue, MaterialReturn, OffcutReturn, ScrapNote, StockTransfer,
                 CostCorrection]


class StockCount(Document):
    PREFIX = "CNT"
    MODULE = "inventory"

    class Scope(models.TextChoices):
        TOP = "top", _("Top items by value (monthly)")
        ALL = "all", _("Everything in the warehouse")
        CHOSEN = "chosen", _("Only the items I add")

    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="+", limit_choices_to=HOLDS_STOCK,
                                  verbose_name=_("warehouse"))
    scope = models.CharField(_("what to count"), max_length=10, choices=Scope.choices, default=Scope.TOP)
    top_items = models.PositiveSmallIntegerField(_("number of top items"), default=50)
    difference_value = models.DecimalField(_("net difference value"), **MONEY, default=ZERO, editable=False)

    class Meta(Document.Meta):
        verbose_name = _("stock count")
        verbose_name_plural = _("8. Stock counts")
        permissions = [("post_stockcount", _("Can finish a stock count")),
                       ("approve_stockcount", _("Can approve count differences")),
                       ("approve_large_stockcount", _("Can approve large count differences"))]


class CountLine(DocumentLine):
    document = models.ForeignKey(StockCount, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="+", limit_choices_to={"active": True},
                             verbose_name=_("item"))
    book_quantity = models.DecimalField(_("quantity in the system"), **QTY, null=True, editable=False)
    last_move = models.BigIntegerField(null=True, editable=False)   # newest movement when the book quantity was read
    counted = models.DecimalField(_("counted quantity"), **QTY, null=True, blank=True,
                                  validators=[MinValueValidator(ZERO)])
    difference_value = models.DecimalField(_("difference value"), **MONEY, null=True, editable=False)
    comment = models.CharField(_("comment"), max_length=200, blank=True)

    class Meta(DocumentLine.Meta):
        verbose_name = _("counted item")
        verbose_name_plural = _("counted items")
        constraints = [models.UniqueConstraint(fields=["document", "item"], name="item_once_per_count")]

    def __str__(self):
        return self.item.code

    @property
    def difference(self):
        if self.counted is None or self.book_quantity is None:
            return None
        return self.counted - self.book_quantity
