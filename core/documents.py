"""What every business document has in common.

A document starts as a draft that can be edited. From then on it only moves
through workflow steps (core/workflow.py): submitted, approved, posted. Once it
has left draft, neither it nor its lines can be edited or deleted; a posted
document is corrected by reversing it.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class NumberSequence(models.Model):
    """Last number used per document type and year, e.g. ISS-2027-00012."""

    prefix = models.CharField(max_length=10)
    year = models.PositiveSmallIntegerField()
    last = models.PositiveIntegerField(default=0)

    class Meta:
        app_label = "core"
        constraints = [models.UniqueConstraint(fields=["prefix", "year"], name="unique_number_sequence")]

    @classmethod
    @transaction.atomic
    def next(cls, prefix, year):
        cls.objects.get_or_create(prefix=prefix, year=year)
        row = cls.objects.select_for_update().get(prefix=prefix, year=year)
        row.last += 1
        row.save(update_fields=["last"])
        return f"{prefix}-{year}-{row.last:05d}"


class Status(models.TextChoices):
    DRAFT = "draft", _("Draft")
    SUBMITTED = "submitted", _("Waiting for approval")
    APPROVED = "approved", _("Approved")
    IN_PROGRESS = "in_progress", _("In progress")
    POSTED = "posted", _("Posted")
    CLOSED = "closed", _("Closed")
    REVERSED = "reversed", _("Reversed")
    CANCELLED = "cancelled", _("Cancelled")


class Document(models.Model):
    PREFIX = "DOC"
    MODULE = None  # code of the module switch

    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    date = models.DateField(_("date"), default=timezone.localdate)
    status = models.CharField(_("status"), max_length=15, choices=Status.choices, default=Status.DRAFT, editable=False)
    notes = models.TextField(_("notes"), blank=True)
    approval_note = models.TextField(_("approval note"), blank=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+",
                                   editable=False, verbose_name=_("created by"))
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+",
                                    editable=False, verbose_name=_("approved by"))
    approved_at = models.DateTimeField(_("approved at"), null=True, editable=False)
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+",
                                  editable=False, verbose_name=_("posted by"))
    posted_at = models.DateTimeField(_("posted at"), null=True, editable=False)

    class Meta:
        abstract = True
        ordering = ["-date", "-id"]

    _by_workflow = False

    def __str__(self):
        return self.number or str(_("(new)"))

    @property
    def is_draft(self):
        return self.status == Status.DRAFT

    @property
    def is_posted(self):
        return self.status == Status.POSTED

    def number_prefix(self):
        return self.PREFIX

    def _left_draft(self):
        return bool(self.pk) and not type(self)._base_manager.filter(pk=self.pk, status=Status.DRAFT).exists()

    def save(self, *args, **kwargs):
        if not self._by_workflow and self._left_draft():
            raise ValidationError(_("%(doc)s is no longer a draft, so it cannot be changed.") % {"doc": self.number})
        if not self.number:
            self.number = NumberSequence.next(self.number_prefix(), self.date.year)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self._left_draft():
            raise ValidationError(_("%(doc)s is no longer a draft, so it cannot be deleted.") % {"doc": self.number})
        return super().delete(*args, **kwargs)


class DocumentLine(models.Model):
    """A line belongs to `document` (each subclass defines that foreign key)."""

    class Meta:
        abstract = True
        ordering = ["id"]

    _by_workflow = False

    def _check_parent(self):
        if not self._by_workflow and self.document_id and self.document._left_draft():
            raise ValidationError(_("%(doc)s is no longer a draft, so it cannot be changed.")
                                  % {"doc": self.document.number})

    def save(self, *args, **kwargs):
        self._check_parent()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._check_parent()
        return super().delete(*args, **kwargs)

    def system_save(self, **kwargs):
        """Used by services to record results (costs, matched quantities) on a line."""
        self._by_workflow = True
        try:
            self.save(**kwargs)
        finally:
            self._by_workflow = False
