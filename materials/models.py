"""The materials list: everything the factory buys and stores.

This is the item card only. Real stock quantities come later from stock
movements; `reference_stock` is what the old Excel file said and is never used
in accounting.
"""

from django.conf import settings
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.signals import pre_save
from django.dispatch import receiver
from django.utils.translation import gettext_lazy as _

from core.models import ItemGroup, UnitOfMeasure
from core.numbering import Numbered


class Material(Numbered):
    RANGE = "material"

    class Usage(models.TextChoices):
        ACTIVE = "active", _("Used in 2026")
        IDLE = "idle", _("In stock, not used in 2026")
        COUNT = "count", _("Count needed")
        NONE = "none", _("No stock, not used in 2026")

    class Kind(models.TextChoices):
        MATERIAL = "material", _("Material")
        PRODUCT = "product", _("Finished product")

    kind = models.CharField(_("item kind"), max_length=10, choices=Kind.choices, default=Kind.MATERIAL)
    group = models.ForeignKey(ItemGroup, on_delete=models.PROTECT, related_name="materials", verbose_name=_("item group"))
    material_type = models.CharField(_("material type"), max_length=120, blank=True)
    unit = models.ForeignKey(UnitOfMeasure, null=True, blank=True, on_delete=models.PROTECT, related_name="materials",
                             verbose_name=_("unit of measure"))
    purchase_unit = models.ForeignKey(UnitOfMeasure, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                      verbose_name=_("purchase unit"), help_text=_("Leave empty when it is bought in the same unit."))
    purchase_factor = models.DecimalField(_("stock units in one purchase unit"), max_digits=12, decimal_places=4, default=1,
                                          validators=[MinValueValidator(Decimal("0.0001"))],
                                          help_text=_("For example 100 when a box holds 100 pieces."))
    unit_assumed = models.BooleanField(_("unit is assumed"), default=False,
                                       help_text=_("The old file did not state the unit. Untick once it is confirmed."))
    # Text, because the old file has values such as 3/4".
    thickness = models.CharField(_("thickness"), max_length=30, blank=True)
    width = models.CharField(_("width"), max_length=30, blank=True)
    length = models.CharField(_("length"), max_length=30, blank=True)
    color_code = models.CharField(_("colour code"), max_length=40, blank=True)
    client_name = models.CharField(_("client in name"), max_length=100, blank=True)
    purchase_price = models.DecimalField(_("purchase price (EGP)"), max_digits=14, decimal_places=4, null=True, blank=True,
                                         validators=[MinValueValidator(0)],
                                         help_text=_("Per unit. Leave empty until it is known."))
    price_estimated = models.BooleanField(_("price is an estimate"), default=False, editable=False)
    price_basis = models.CharField(_("where the price came from"), max_length=300, blank=True, editable=False)
    reorder_level = models.DecimalField(_("reorder level"), max_digits=14, decimal_places=3, null=True, blank=True,
                                        validators=[MinValueValidator(0)],
                                        help_text=_("When the stock falls below this quantity, the item appears on the purchasing list."))
    usage = models.CharField(_("usage"), max_length=10, choices=Usage.choices, blank=True)
    reference_stock = models.DecimalField(_("stock in the old Excel"), max_digits=14, decimal_places=3, null=True,
                                          blank=True, help_text=_("Copied from the Excel file, not a physical count."))
    possible_duplicates = models.CharField(_("possible duplicate of"), max_length=200, blank=True)
    review_note = models.TextField(_("to check"), blank=True)
    reviewed = models.BooleanField(_("checked"), default=False)
    original_name = models.CharField(_("name in the old Excel"), max_length=250, blank=True)
    source = models.CharField(_("place in the old Excel"), max_length=100, blank=True)

    def range_key(self):
        return ("product", None) if self.kind == self.Kind.PRODUCT else ("other", self.group if self.group_id else None)

    @property
    def buying_unit(self):
        return self.purchase_unit or self.unit

    class Meta(Numbered.Meta):
        verbose_name = _("material")
        verbose_name_plural = _("materials")
        permissions = [
            ("view_material_price", _("Can see material prices")),
            ("import_material", _("Can import materials from Excel")),
        ]


@receiver(pre_save, sender=Material)
def no_estimates_on_live(sender, instance, **kwargs):
    """Estimated prices are for trying the Test system. A signal, so that loading a data file is covered too."""
    if instance.price_estimated and settings.ESHRAKA_ENV != "test":
        raise ValidationError(_("Estimated prices are allowed on the Test system only."))
