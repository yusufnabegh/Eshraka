"""The ledger: the only place where accounting entries are written.

Rules enforced here (and tested in ledger/tests):
- every entry balances (total debit = total credit, and more than zero);
- a posted entry and its lines can never be changed or deleted, only reversed;
- nothing can be posted into a locked month.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

MONEY = {"max_digits": 18, "decimal_places": 2}
ZERO = Decimal("0.00")


class Account(models.Model):
    class Type(models.TextChoices):
        ASSET = "asset", _("Asset")
        LIABILITY = "liability", _("Liability")
        EQUITY = "equity", _("Equity")
        INCOME = "income", _("Income")
        EXPENSE = "expense", _("Expense")

    code = models.CharField(_("code"), max_length=20, unique=True)
    name_ar = models.CharField(_("name (Arabic)"), max_length=200)
    name_en = models.CharField(_("name (English)"), max_length=200, blank=True)
    type = models.CharField(_("type"), max_length=10, choices=Type.choices)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children",
                               verbose_name=_("parent account"))
    is_group = models.BooleanField(_("group account"), default=False,
                                   help_text=_("Group accounts only total their children; entries cannot use them."))
    active = models.BooleanField(_("active"), default=True)
    documents_only = models.BooleanField(
        _("documents only"), default=False,
        help_text=_("Only documents (receipts, issues, invoices) post to this account; manual entries are refused."))

    class Meta:
        ordering = ["code"]
        verbose_name = _("account")
        verbose_name_plural = _("chart of accounts")

    def __str__(self):
        name = self.name_en if (get_language() or "ar").startswith("en") and self.name_en else self.name_ar
        return f"{self.code} - {name}"

    @property
    def debit_normal(self):
        return self.type in (self.Type.ASSET, self.Type.EXPENSE)

    def clean(self):
        before = Account.objects.filter(pk=self.pk).first() if self.pk else None
        if before and before.lines.exists():
            for name in ("type", "is_group"):
                if getattr(before, name) != getattr(self, name):
                    raise ValidationError({name: _("This account already has entries, so this cannot change. Add a new account instead.")})
        if self.parent_id:
            if not self.parent.is_group:
                raise ValidationError({"parent": _("The parent must be a group account.")})
            if self.parent.type != self.type:
                raise ValidationError({"parent": _("The parent must have the same type.")})


class FiscalPeriod(models.Model):
    """One calendar month. Once locked, nothing more can be posted into it."""

    year = models.PositiveSmallIntegerField(_("year"))
    month = models.PositiveSmallIntegerField(_("month"))
    locked = models.BooleanField(_("locked"), default=False)
    locked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+", verbose_name=_("locked by"))
    locked_at = models.DateTimeField(_("locked at"), null=True, blank=True)

    class Meta:
        ordering = ["-year", "-month"]
        constraints = [
            models.UniqueConstraint(fields=["year", "month"], name="unique_fiscal_period"),
            models.CheckConstraint(condition=Q(month__gte=1, month__lte=12), name="fiscal_period_month_range"),
        ]
        permissions = [("lock_fiscalperiod", _("Can lock or unlock a month"))]
        verbose_name = _("accounting month")
        verbose_name_plural = _("accounting months")

    def __str__(self):
        return f"{self.year}-{self.month:02d}"


class JournalEntry(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        POSTED = "posted", _("Posted")

    class Source(models.TextChoices):
        MANUAL = "manual", _("Manual entry")
        AUTOMATIC = "automatic", _("Automatic (from a module)")

    number = models.CharField(_("number"), max_length=30, unique=True, blank=True)
    date = models.DateField(_("date"))
    memo = models.CharField(_("description"), max_length=300, blank=True)
    reference = models.CharField(_("reference"), max_length=100, blank=True)
    source = models.CharField(_("source"), max_length=10, choices=Source.choices, default=Source.MANUAL)
    source_event = models.CharField(
        _("source event"), max_length=150, null=True, blank=True, unique=True,
        help_text=_("Set for automatic entries; stops the same business event from being posted twice."),
    )
    status = models.CharField(_("status"), max_length=10, choices=Status.choices, default=Status.DRAFT)
    reversal_of = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="reversed_by", verbose_name=_("reverses entry"))
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="+", verbose_name=_("created by"))
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+", verbose_name=_("posted by"))
    posted_at = models.DateTimeField(_("posted at"), null=True, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        permissions = [
            ("post_journalentry", _("Can post a journal entry")),
            ("reverse_journalentry", _("Can reverse a posted journal entry")),
        ]
        verbose_name = _("journal entry")
        verbose_name_plural = _("journal entries")

    def __str__(self):
        return f"{self.number or _('(new)')} {self.date} {self.memo}"

    @property
    def is_posted(self):
        return self.status == self.Status.POSTED

    def totals(self):
        agg = self.lines.aggregate(d=models.Sum("debit"), c=models.Sum("credit"))
        return agg["d"] or ZERO, agg["c"] or ZERO

    def save(self, *args, **kwargs):
        if self.pk:
            was_posted = JournalEntry.objects.filter(pk=self.pk, status=self.Status.POSTED).exists()
            if was_posted:
                raise ValidationError(_("A posted entry cannot be changed. Reverse it instead."))
        super().save(*args, **kwargs)
        if not self.number:
            self.number = f"JE-{self.pk:06d}"
            super().save(update_fields=["number"])

    def delete(self, *args, **kwargs):
        if self.pk and JournalEntry.objects.filter(pk=self.pk, status=self.Status.POSTED).exists():
            raise ValidationError(_("A posted entry cannot be deleted. Reverse it instead."))
        return super().delete(*args, **kwargs)


class JournalLine(models.Model):
    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name="lines", verbose_name=_("entry"))
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="lines", verbose_name=_("account"))
    debit = models.DecimalField(_("debit"), **MONEY, default=ZERO)
    credit = models.DecimalField(_("credit"), **MONEY, default=ZERO)
    cost_center = models.ForeignKey("core.CostCenter", null=True, blank=True, on_delete=models.PROTECT,
                                    verbose_name=_("cost centre"))
    description = models.CharField(_("description"), max_length=300, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(debit__gte=0) & Q(credit__gte=0), name="journal_line_not_negative"),
            models.CheckConstraint(
                condition=(Q(debit__gt=0) & Q(credit=0)) | (Q(credit__gt=0) & Q(debit=0)),
                name="journal_line_one_side",
            ),
        ]
        verbose_name = _("journal line")
        verbose_name_plural = _("journal lines")

    def __str__(self):
        return f"{self.account.code} D{self.debit} C{self.credit}"

    def clean(self):
        if self.debit < 0 or self.credit < 0:
            raise ValidationError(_("Amounts cannot be negative."))
        if (self.debit > 0) == (self.credit > 0):
            raise ValidationError(_("Each line needs either a debit or a credit, not both."))

    def _entry_posted(self):
        return JournalEntry.objects.filter(pk=self.entry_id, status=JournalEntry.Status.POSTED).exists()

    def save(self, *args, **kwargs):
        if self._entry_posted():
            raise ValidationError(_("Lines of a posted entry cannot be changed."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self._entry_posted():
            raise ValidationError(_("Lines of a posted entry cannot be deleted."))
        return super().delete(*args, **kwargs)
