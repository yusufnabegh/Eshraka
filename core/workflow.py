"""Workflow steps: the only way a document moves from one status to the next.

Every step checks, in one place: the module is switched on, the document is in
the right status, the user has the permission, and (where asked) that the user
is not the person who created the document. The screens, imports and tests all
go through perform(), so no control can be skipped.
"""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from .documents import Status


class WorkflowError(ValidationError):
    pass


@dataclass(frozen=True)
class Step:
    key: str
    label: object
    from_status: tuple
    perm: str
    func: object                 # func(doc, user, reason) -> optional message
    other_person: bool = False   # the creator may not do this step
    needs_reason: bool = False
    danger: bool = False
    visible: object = None       # optional func(doc) -> bool
    module: str = ""             # set when another module adds the step: gone while that module is off


_STEPS = {}


def register(model, *steps):
    _STEPS[model] = {step.key: step for step in steps}


def extend(model, *steps):
    """A later module adds or replaces steps on an existing document."""
    _STEPS[model].update({step.key: step for step in steps})


def steps_for(model):
    from features.registry import is_enabled

    return {key: s for key, s in _STEPS.get(model, {}).items() if not s.module or is_enabled(s.module)}


def available(doc, user):
    if not doc.pk:
        return []
    return [s for s in steps_for(type(doc)).values()
            if doc.status in s.from_status and user.has_perm(s.perm) and (s.visible is None or s.visible(doc))]


def on_draft(model, user):
    """Steps a person may take straight from the edit screen of a draft."""
    return [s for s in steps_for(model).values() if Status.DRAFT in s.from_status and user.has_perm(s.perm)]


@transaction.atomic
def perform(doc, key, user, reason=""):
    from features.registry import is_enabled

    from .models import AuditLog

    step = steps_for(type(doc)).get(key)
    if step is None:
        raise WorkflowError(_("Unknown step."))
    if doc.MODULE and not is_enabled(doc.MODULE):
        raise WorkflowError(_("This module is switched off."))
    if user is None or not user.has_perm(step.perm):
        raise WorkflowError(_("You do not have permission for this step."))
    # Lock the row so two people cannot take the same step at the same moment.
    fresh = type(doc)._base_manager.select_for_update(of=("self",)).get(pk=doc.pk)
    if fresh.status not in step.from_status or (step.visible and not step.visible(fresh)):
        raise WorkflowError(_("%(doc)s is '%(status)s', so this step is not possible.")
                            % {"doc": fresh.number, "status": fresh.get_status_display()})
    if step.other_person and fresh.created_by_id == user.pk:
        raise WorkflowError(_("You created this document, so another person must do this step."))
    reason = (reason or "").strip()
    if step.needs_reason and not reason:
        raise WorkflowError(_("Write the reason first."))
    message = step.func(fresh, user, reason)
    doc.go_to = getattr(fresh, "go_to", None)   # a step may open the next document it made
    AuditLog.objects.create(user=user, action=AuditLog.Action.UPDATE, model=type(doc)._meta.label,
                            object_id=str(doc.pk),
                            summary=f"{fresh.number}: {key} → {fresh.status}" + (f" ({reason})" if reason else ""))
    doc.refresh_from_db()
    return message


def move(doc, status, user=None, *, stamp=None, note=None):
    """Called by step functions to change the status. stamp: 'approved' or 'posted'."""
    doc.status = status
    if stamp:
        setattr(doc, f"{stamp}_by", user)
        setattr(doc, f"{stamp}_at", timezone.now())
    if note is not None:
        doc.approval_note = note
    doc._by_workflow = True
    try:
        doc.save()
    finally:
        doc._by_workflow = False


# Ready-made step functions -------------------------------------------------

def submit(doc, user, reason):
    if hasattr(doc, "lines") and not doc.lines.exists():
        raise WorkflowError(_("Add at least one line first."))
    if hasattr(doc, "check_ready"):
        doc.check_ready()
    move(doc, Status.SUBMITTED, note="")


def approve(doc, user, reason):
    move(doc, Status.APPROVED, user, stamp="approved")


def send_back(doc, user, reason):
    move(doc, Status.DRAFT, note=reason)


def cancel(doc, user, reason):
    move(doc, Status.CANCELLED, note=reason)
