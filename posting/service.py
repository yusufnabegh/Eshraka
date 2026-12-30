"""The one entry point modules use: publish(event)."""

from decimal import Decimal

from django.utils.translation import gettext as _

from ledger import services as ledger
from ledger.models import JournalEntry

from .events import BusinessEvent
from .models import AccountMapping
from .registry import get_rule


class PostingError(ledger.LedgerError):
    pass


class Accounts:
    """Looks up accounts by mapping key, so rules never hard-code account codes."""

    def __init__(self):
        self._cache = {}

    def __call__(self, key):
        if key not in self._cache:
            mapping = AccountMapping.objects.select_related("account").filter(key=key).first()
            if mapping is None:
                raise PostingError(_("No account is set for '%(key)s'. Set it in Account mappings.") % {"key": key})
            self._cache[key] = mapping.account
        return self._cache[key]


def build_lines(event: BusinessEvent):
    spec = get_rule(event.type)
    if spec is None:
        raise PostingError(_("There is no posting rule for '%(type)s'.") % {"type": event.type})
    missing = [name for name in spec.required if name not in event.amounts]
    if missing:
        raise PostingError(_("Event '%(type)s' is missing amounts: %(names)s")
                           % {"type": event.type, "names": ", ".join(missing)})
    for name, value in event.amounts.items():
        if Decimal(value) < 0:
            raise PostingError(_("Amount '%(name)s' cannot be negative.") % {"name": name})
    lines = spec.func(event, Accounts())
    # Lines with nothing on them (e.g. zero VAT) are dropped.
    return [l for l in lines if Decimal(l.debit) > 0 or Decimal(l.credit) > 0]


def publish(event: BusinessEvent, user=None) -> JournalEntry:
    """Turn a business event into a posted, balanced journal entry.
    Publishing the same event twice returns the first entry."""
    existing = JournalEntry.objects.filter(source_event=event.source_event).first()
    if existing:
        return existing
    lines = build_lines(event)
    return ledger.record_automatic(
        date=event.date, lines=lines, memo=event.memo or event.type, reference=event.reference,
        source_event=event.source_event, user=user,
    )


def reverse_event(key, user=None, date=None, memo=""):
    """Reverse every entry a document posted. key is the document's number."""
    entries = JournalEntry.objects.filter(source_event__endswith=f":{key}", reversed_by__isnull=True)
    return [ledger.reverse(entry, user=user, date=date, memo=memo) for entry in entries]
