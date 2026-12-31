"""Shared core: company settings and the basic lists every module uses."""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from . import guards

MONEY = {"max_digits": 18, "decimal_places": 2}


class CompanySettings(models.Model):
    """The *Eshraka Settings* screen. There is exactly one row."""

    company_name_ar = models.CharField(_("company name (Arabic)"), max_length=200, default="إشراقة للأثاث")
    company_name_en = models.CharField(_("company name (English)"), max_length=200, default="Eshraka Furniture")
    tax_number = models.CharField(_("tax registration number"), max_length=50, blank=True)
    currency = models.CharField(_("currency"), max_length=3, default="EGP")
    fiscal_year_start_month = models.PositiveSmallIntegerField(
        _("fiscal year start month"), default=1,
        help_text=_("1 = January. Eshraka's fiscal year runs January to December."),
    )
    vat_rate = models.DecimalField(_("standard VAT rate %"), max_digits=5, decimal_places=2, default=Decimal("14.00"))
    purchasing_officer_limit = models.DecimalField(
        _("purchasing officer approval limit"), **MONEY, default=Decimal("20000"),
        help_text=_("Purchases up to this amount are approved by the purchasing officer."),
    )
    manager_limit = models.DecimalField(
        _("factory manager / accountant approval limit"), **MONEY, default=Decimal("100000"),
        help_text=_("Above the purchasing limit and up to this amount: factory manager or accountant. Above it: owner."),
    )
    default_deposit_percent = models.DecimalField(
        _("default deposit % for made-to-order"), max_digits=5, decimal_places=2, default=Decimal("50.00"),
    )
    minimum_margin_percent = models.DecimalField(
        _("minimum profit margin % on quotations"), max_digits=5, decimal_places=2, default=Decimal("20.00"),
    )
    maximum_discount_percent = models.DecimalField(
        _("discount % that needs no owner approval"), max_digits=5, decimal_places=2, default=Decimal("10.00"))
    price_tolerance_percent = models.DecimalField(
        _("purchase price increase % allowed without a reason"), max_digits=5, decimal_places=2, default=Decimal("5.00"))
    receipt_tolerance_percent = models.DecimalField(
        _("over-receipt % allowed"), max_digits=5, decimal_places=2, default=Decimal("5.00"))
    match_tolerance_percent = models.DecimalField(
        _("three-way match tolerance %"), max_digits=5, decimal_places=2, default=Decimal("1.00"))
    count_tolerance_percent = models.DecimalField(
        _("count difference % that needs no approval"), max_digits=5, decimal_places=2, default=Decimal("2.00"))
    allow_manual_entries = models.BooleanField(
        _("allow manual accounting entries"), default=False,
        help_text=_("Off: entries come only from documents such as receipts and issues. "
                    "On: the accountant writes an entry and a second person posts it."))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Eshraka settings")
        verbose_name_plural = _("Eshraka settings")

    def __str__(self):
        return str(_("Eshraka settings"))

    def clean(self):
        if not 1 <= self.fiscal_year_start_month <= 12:
            raise ValidationError({"fiscal_year_start_month": _("Month must be between 1 and 12.")})
        if self.manager_limit < self.purchasing_officer_limit:
            raise ValidationError({"manager_limit": _("Must be at least the purchasing officer limit.")})

    def save(self, *args, **kwargs):
        self.pk = 1  # singleton
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("The settings cannot be deleted."))

    @classmethod
    def load(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    def approver_level(self, amount):
        """Who must approve a purchase of this amount: 'purchasing', 'manager' or 'owner'."""
        if amount <= self.purchasing_officer_limit:
            return "purchasing"
        if amount <= self.manager_limit:
            return "manager"
        return "owner"


class BilingualNamed(models.Model):
    code = models.CharField(_("code"), max_length=30, unique=True)
    name_ar = models.CharField(_("name (Arabic)"), max_length=200)
    name_en = models.CharField(_("name (English)"), max_length=200, blank=True)
    active = models.BooleanField(_("active"), default=True)

    class Meta:
        abstract = True
        ordering = ["code"]

    def clean(self):
        super().clean()
        guards.check(self)

    def __str__(self):
        from django.utils.translation import get_language

        name = self.name_en if (get_language() or "ar").startswith("en") and self.name_en else self.name_ar
        return f"{self.code} - {name}"


class CostCenter(BilingualNamed):
    """A cost object: where cost lands. Showroom, factory and administration are
    set up once; each project, project stage and job order adds its own row
    through its module, so every cost can be followed to one of them."""

    class Kind(models.TextChoices):
        SHOWROOM = "showroom", _("Showroom")
        FACTORY = "factory", _("Factory")
        PROJECT = "project", _("Project")
        ADMIN = "admin", _("Administration")
        STAGE = "stage", _("Project stage")
        JOB = "job", _("Job order")

    kind = models.CharField(_("kind"), max_length=20, choices=Kind.choices)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children",
                               verbose_name=_("belongs to"))

    class Meta(BilingualNamed.Meta):
        verbose_name = _("cost centre")
        verbose_name_plural = _("cost centres")


class Warehouse(BilingualNamed):
    class Kind(models.TextChoices):
        RAW = "raw", _("Raw materials")
        WIP = "wip", _("Work in progress")
        FINISHED = "finished", _("Finished goods")
        SHOWROOM = "showroom", _("Showroom")
        PROJECT_SITE = "project_site", _("Project site")
        SCRAP = "scrap", _("Scrap and offcuts")

    kind = models.CharField(_("kind"), max_length=20, choices=Kind.choices)

    class Meta(BilingualNamed.Meta):
        verbose_name = _("warehouse")
        verbose_name_plural = _("warehouses")


class UnitOfMeasure(BilingualNamed):
    class Meta(BilingualNamed.Meta):
        verbose_name = _("unit of measure")
        verbose_name_plural = _("units of measure")


class ItemGroup(BilingualNamed):
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children",
                               verbose_name=_("parent group"))

    class Meta(BilingualNamed.Meta):
        verbose_name = _("item group")
        verbose_name_plural = _("item groups")


class AuditLog(models.Model):
    """Who changed what and when. Rows are never edited or deleted."""

    class Action(models.TextChoices):
        CREATE = "create", _("Created")
        UPDATE = "update", _("Changed")
        DELETE = "delete", _("Deleted")

    at = models.DateTimeField(_("time"), auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             verbose_name=_("user"))
    action = models.CharField(_("action"), max_length=10, choices=Action.choices)
    model = models.CharField(_("record type"), max_length=100)
    object_id = models.CharField(_("record id"), max_length=50)
    summary = models.TextField(_("summary"), blank=True)

    class Meta:
        ordering = ["-at"]
        verbose_name = _("audit log entry")
        verbose_name_plural = _("audit log")

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.user} {self.action} {self.model}#{self.object_id}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError(_("Audit log entries cannot be changed."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("Audit log entries cannot be deleted."))


class PasswordStatus(models.Model):
    """Whether a user is still on a temporary password set by someone else.

    Set automatically: when an administrator creates a user or sets a user's
    password, the user must choose their own password at the next login."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="password_status", verbose_name=_("user"))
    must_change = models.BooleanField(_("must choose a new password at next login"), default=False)
    set_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="+", verbose_name=_("temporary password set by"))
    changed_at = models.DateTimeField(_("changed at"), auto_now=True)

    class Meta:
        verbose_name = _("password status")
        verbose_name_plural = _("password statuses")

    def __str__(self):
        return str(self.user)

    @classmethod
    def must_change_for(cls, user):
        return cls.objects.filter(user=user, must_change=True).exists()


from .documents import NumberSequence  # noqa: E402,F401  (a table that belongs to core)


from . import numbering  # noqa: E402,F401  (its NumberRange table belongs to this app)
