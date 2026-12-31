"""Number ranges for master data, like SAP: every supplier, material and
customer takes the next free number of the range for its type or group.

A record inherits `Numbered`, names its RANGE and answers range_key(). The
ranges themselves are rows people can change; numbers already given never
change.
"""

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from .models import BilingualNamed, ItemGroup


class NumberRange(models.Model):
    class Object(models.TextChoices):
        MATERIAL = "material", _("Material")
        SUPPLIER = "supplier", _("Supplier")
        CUSTOMER = "customer", _("Customer")

    class Category(models.TextChoices):
        OTHER = "other", _("All others")
        GROUP = "group", _("One item group")
        PRODUCT = "product", _("Finished products")
        LOCAL = "local", _("Local supplier")
        FOREIGN = "foreign", _("Foreign supplier")
        SERVICE = "service", _("Service supplier or subcontractor")
        PERSON = "person", _("Person")
        COMPANY = "company", _("Company or organisation")

    ALLOWED = {
        "material": ("other", "group", "product"),
        "supplier": ("other", "local", "foreign", "service"),
        "customer": ("other", "person", "company"),
    }

    object = models.CharField(_("used for"), max_length=10, choices=Object.choices)
    category = models.CharField(_("type"), max_length=10, choices=Category.choices, default=Category.OTHER)
    group = models.ForeignKey(ItemGroup, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                              verbose_name=_("item group"), help_text=_("Only when the type is one item group."))
    first = models.PositiveIntegerField(_("from number"))
    last = models.PositiveIntegerField(_("to number"))
    current = models.PositiveIntegerField(_("last number given"), default=0, editable=False)

    class Meta:
        app_label = "core"
        ordering = ["first"]
        verbose_name = _("number range")
        verbose_name_plural = _("number ranges")

    def __str__(self):
        name = self.group.name_ar if self.group_id else self.get_category_display()
        return f"{self.get_object_display()} - {name}: {self.first} - {self.last}"

    @property
    def upcoming(self):
        """The next number to try, or None when the range is full."""
        number = self.current + 1 if self.first <= self.current <= self.last else self.first
        return number if number <= self.last else None

    @property
    def left(self):
        return self.last - self.upcoming + 1 if self.upcoming else 0

    @property
    def nearly_full(self):
        return self.left * 10 < self.last - self.first + 1

    def clean(self):
        if self.first is None or self.last is None:
            return
        if self.category not in self.ALLOWED.get(self.object, ()):
            raise ValidationError({"category": _("This type does not belong to what the range is used for.")})
        if (self.category == self.Category.GROUP) != bool(self.group_id):
            raise ValidationError({"group": _("Choose an item group exactly when the type is one item group.")})
        if self.first < 1 or self.first > self.last or len(str(self.first)) != len(str(self.last)):
            raise ValidationError({"last": _("The range must go up, and both numbers must have the same number of digits.")})
        others = NumberRange.objects.exclude(pk=self.pk)
        if others.filter(object=self.object, category=self.category, group=self.group_id).exists():
            raise ValidationError(_("There is already a range for this. Change that one instead."))
        clash = others.filter(first__lte=self.last, last__gte=self.first).first()
        if clash:
            raise ValidationError(_("These numbers overlap with: %(range)s") % {"range": clash})

    @classmethod
    def choose(cls, object, category, group=None):
        """The range of the item group, else of its parent group, else of the type, else 'all others'."""
        rows = {(r.category, r.group_id): r for r in cls.objects.filter(object=object)}
        seen = set()
        while group is not None and group.pk not in seen:
            if ("group", group.pk) in rows:
                return rows["group", group.pk]
            seen.add(group.pk)
            group = group.parent
        found = rows.get((category, None)) or rows.get(("other", None))
        if found is None:
            raise ValidationError(gettext("There is no number range for this. Ask the system administrator to add one."))
        return found

    @classmethod
    @transaction.atomic
    def take(cls, chosen, model):
        """Give the next number. The row is locked, so two people never get the same one."""
        row = cls.objects.select_for_update(of=("self",)).get(pk=chosen.pk)
        while (number := row.upcoming) is not None:
            row.current = number
            if not model.objects.filter(code=str(number)).exists():
                row.save(update_fields=["current"])
                return str(number)
        raise ValidationError(gettext("The number range is full: %(range)s. Ask the system administrator to extend it.") % {
            "range": row})


class Numbered(BilingualNamed):
    """Master data whose code is given by the system and never typed."""

    RANGE = None

    code = models.CharField(_("number"), max_length=30, unique=True, blank=True, editable=False)
    old_code = models.CharField(_("old number"), max_length=30, blank=True, db_index=True,
                                help_text=_("The number on paper cards and old Excel files. You can search by it."))

    class Meta(BilingualNamed.Meta):
        abstract = True
        constraints = [models.UniqueConstraint(fields=["old_code"], condition=~Q(old_code=""), name="%(class)s_old_code_once")]

    def range_key(self):
        """(category, item group or None)"""
        raise NotImplementedError

    def clean(self):
        super().clean()
        self.old_code = self.old_code.strip()
        if not self.code and not NumberRange.choose(self.RANGE, *self.range_key()).upcoming:
            raise ValidationError(_("The number range is full. Ask the system administrator to extend it."))

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = NumberRange.take(NumberRange.choose(self.RANGE, *self.range_key()), type(self))
        super().save(*args, **kwargs)


# Starting ranges ------------------------------------------------------------

GROUP_RANGES = {"RAW-WOOD": 110001, "BOARDS": 120001, "VENEER": 130001, "HARDWARE": 140001, "FINISH": 150001, "UPHOL": 160001,
                "SERVICES": 170001}
RANGES = [
    ("material", "other", 190001, 199999),
    ("material", "product", 200001, 299999),
    ("customer", "person", 300001, 349999),
    ("customer", "company", 350001, 389999),
    ("customer", "other", 390001, 399999),
    ("supplier", "local", 500001, 549999),
    ("supplier", "foreign", 550001, 579999),
    ("supplier", "service", 580001, 589999),
    ("supplier", "other", 590001, 599999),
]


def seed_ranges(ranges, groups):
    """Add missing starting ranges. Takes the model classes, so that migrations can use it too. Never
    changes a range, and skips one whose numbers are used by a range people made."""
    wanted = [("material", "group", groups.objects.filter(code=code).first(), first, first + 9998)
              for code, first in GROUP_RANGES.items()]
    wanted = [w for w in wanted if w[2]] + [(o, c, None, first, last) for o, c, first, last in RANGES]
    for object, category, group, first, last in wanted:
        if not ranges.objects.filter(object=object, category=category, group=group).exists() and not ranges.objects.filter(
                first__lte=last, last__gte=first).exists():
            ranges.objects.create(object=object, category=category, group=group, first=first, last=last)


def renumber(model, ranges, choose):
    """One-time move of existing records to the new numbers, in the order of their old codes."""
    with transaction.atomic():
        rows = list(model.objects.order_by("code"))
        taken, used = set(model.objects.values_list("code", flat=True)), {}
        for row in rows:
            range_ = choose(row)
            number = used.get(range_.pk, max(range_.current, range_.first - 1)) + 1
            while str(number) in taken:
                number += 1
            if number > range_.last:
                raise ValueError(f"The number range {range_.first} - {range_.last} is too small.")
            used[range_.pk] = number
            row.old_code, row.code = row.code, str(number)
        model.objects.bulk_update(rows, ["old_code", "code"], batch_size=500)
        for pk, number in used.items():
            ranges.objects.filter(pk=pk).update(current=number)
