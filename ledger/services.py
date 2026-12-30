"""Ledger services. Every other module goes through these functions (usually
via the posting layer) and never writes entries directly."""

from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import ZERO, Account, FiscalPeriod, JournalEntry, JournalLine


class LedgerError(ValidationError):
    pass


@dataclass
class Line:
    account: Account
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    cost_center: object = None
    description: str = ""


def _money(value):
    return Decimal(value).quantize(Decimal("0.01"))


def period_for(day: date_type) -> FiscalPeriod:
    period, _created = FiscalPeriod.objects.get_or_create(year=day.year, month=day.month)
    return period


def ensure_open(day: date_type):
    if period_for(day).locked:
        raise LedgerError(_("The month %(period)s is locked. Nothing more can be posted into it.")
                          % {"period": f"{day.year}-{day.month:02d}"})


def validate_lines(lines):
    if len(lines) < 2:
        raise LedgerError(_("An entry needs at least two lines."))
    total_debit = total_credit = ZERO
    for line in lines:
        debit, credit = _money(line.debit), _money(line.credit)
        if debit < 0 or credit < 0:
            raise LedgerError(_("Amounts cannot be negative."))
        if (debit > 0) == (credit > 0):
            raise LedgerError(_("Each line needs either a debit or a credit, not both."))
        if line.account.is_group:
            raise LedgerError(_("Account %(acc)s is a group account and cannot be used in entries.")
                              % {"acc": line.account.code})
        if not line.account.active:
            raise LedgerError(_("Account %(acc)s is not active.") % {"acc": line.account.code})
        total_debit += debit
        total_credit += credit
    if total_debit != total_credit:
        raise LedgerError(_("The entry does not balance: debit %(d)s, credit %(c)s.")
                          % {"d": total_debit, "c": total_credit})
    if total_debit == ZERO:
        raise LedgerError(_("The entry total cannot be zero."))
    return total_debit


def manual_entries_allowed():
    from core.models import CompanySettings

    return CompanySettings.load().allow_manual_entries


def ensure_manual_allowed():
    """Entries from documents, and reversals, never pass through here."""
    if not manual_entries_allowed():
        raise LedgerError(_("Manual accounting entries are switched off in Eshraka settings. "
                            "Entries come from documents only."))


@transaction.atomic
def create_draft(*, date, lines, memo="", reference="", user=None):
    """A manual entry starts as a draft; a second person posts it."""
    ensure_manual_allowed()
    entry = JournalEntry.objects.create(date=date, memo=memo, reference=reference,
                                        source=JournalEntry.Source.MANUAL, created_by=user)
    for line in lines:
        JournalLine.objects.create(entry=entry, account=line.account, debit=_money(line.debit),
                                   credit=_money(line.credit), cost_center=line.cost_center,
                                   description=line.description)
    return entry


@transaction.atomic
def post(entry: JournalEntry, user=None):
    """Post a draft entry after checking every rule."""
    entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
    if entry.is_posted:
        raise LedgerError(_("This entry is already posted."))
    if entry.source == JournalEntry.Source.MANUAL:
        ensure_manual_allowed()
        if user is None:
            raise LedgerError(_("A manual entry must be posted by a user."))
        if entry.created_by_id and entry.created_by_id == user.pk:
            raise LedgerError(_("You cannot post an entry you created yourself. Another person must approve it."))
    lines = [Line(l.account, l.debit, l.credit, l.cost_center, l.description)
             for l in entry.lines.select_related("account")]
    validate_lines(lines)
    if entry.source == JournalEntry.Source.MANUAL:
        for line in lines:
            if line.account.documents_only:
                raise LedgerError(_("Account %(acc)s takes entries from documents only, not manual entries.")
                                  % {"acc": line.account.code})
    ensure_open(entry.date)
    entry.status = JournalEntry.Status.POSTED
    entry.posted_by = user
    entry.posted_at = timezone.now()
    entry.save()
    return entry


@transaction.atomic
def record_automatic(*, date, lines, memo, source_event, reference="", user=None):
    """Used only by the posting layer: create and post in one step.
    The same source_event is never posted twice."""
    existing = JournalEntry.objects.filter(source_event=source_event).first()
    if existing:
        return existing
    validate_lines(lines)
    ensure_open(date)
    entry = JournalEntry.objects.create(date=date, memo=memo, reference=reference,
                                        source=JournalEntry.Source.AUTOMATIC, source_event=source_event,
                                        created_by=user)
    for line in lines:
        JournalLine.objects.create(entry=entry, account=line.account, debit=_money(line.debit),
                                   credit=_money(line.credit), cost_center=line.cost_center,
                                   description=line.description)
    entry.status = JournalEntry.Status.POSTED
    entry.posted_by = user
    entry.posted_at = timezone.now()
    entry.save()
    return entry


@transaction.atomic
def reverse(entry: JournalEntry, user=None, date=None, memo=""):
    """Correct a posted entry by posting its mirror image."""
    entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
    if not entry.is_posted:
        raise LedgerError(_("Only posted entries can be reversed. Delete or edit the draft instead."))
    if hasattr(entry, "reversed_by"):
        raise LedgerError(_("This entry has already been reversed."))
    if entry.reversal_of_id:
        raise LedgerError(_("A reversal cannot itself be reversed. Post a new entry instead."))
    day = date or timezone.localdate()
    ensure_open(day)
    lines = [Line(l.account, l.credit, l.debit, l.cost_center, l.description)
             for l in entry.lines.select_related("account")]
    validate_lines(lines)
    rev = JournalEntry.objects.create(
        date=day, memo=memo or _("Reversal of %(num)s") % {"num": entry.number}, reference=entry.number,
        source=entry.source, reversal_of=entry, created_by=user,
    )
    for line in lines:
        JournalLine.objects.create(entry=rev, account=line.account, debit=line.debit, credit=line.credit,
                                   cost_center=line.cost_center, description=line.description)
    rev.status = JournalEntry.Status.POSTED
    rev.posted_by = user
    rev.posted_at = timezone.now()
    rev.save()
    return rev


@transaction.atomic
def lock_period(year, month, user=None):
    period, _created = FiscalPeriod.objects.select_for_update().get_or_create(year=year, month=month)
    if JournalEntry.objects.filter(date__year=year, date__month=month, status=JournalEntry.Status.DRAFT).exists():
        raise LedgerError(_("Post or delete the draft entries of %(p)s before locking it.") % {"p": period})
    period.locked = True
    period.locked_by = user
    period.locked_at = timezone.now()
    period.save()
    return period


def balance(account: Account, until=None, cost_center=None):
    """Balance in the account's normal direction (debit for assets and expenses)."""
    qs = JournalLine.objects.filter(entry__status=JournalEntry.Status.POSTED)
    if account.is_group:
        codes = _descendant_ids(account)
        qs = qs.filter(account_id__in=codes)
    else:
        qs = qs.filter(account=account)
    if until:
        qs = qs.filter(entry__date__lte=until)
    if cost_center:
        qs = qs.filter(cost_center=cost_center)
    from django.db.models import Sum

    agg = qs.aggregate(d=Sum("debit"), c=Sum("credit"))
    d, c = agg["d"] or ZERO, agg["c"] or ZERO
    return d - c if account.debit_normal else c - d


def _descendant_ids(account):
    ids, frontier = [], [account.pk]
    while frontier:
        children = list(Account.objects.filter(parent_id__in=frontier).values_list("pk", flat=True))
        ids.extend(children)
        frontier = children
    return ids


def trial_balance(until=None):
    """Rows of (account, debit total, credit total) for every leaf account with movement."""
    from django.db.models import Sum

    qs = JournalLine.objects.filter(entry__status=JournalEntry.Status.POSTED)
    if until:
        qs = qs.filter(entry__date__lte=until)
    rows = qs.values("account").annotate(d=Sum("debit"), c=Sum("credit")).order_by("account__code")
    accounts = {a.pk: a for a in Account.objects.filter(pk__in=[r["account"] for r in rows])}
    return [(accounts[r["account"]], r["d"] or ZERO, r["c"] or ZERO) for r in rows]
