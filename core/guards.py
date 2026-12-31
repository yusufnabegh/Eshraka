"""Fields that may no longer change once other records depend on them.

A module registers what it depends on; the list screens in core refuse the
change without knowing about that module. Example: inventory registers the kind
of a warehouse, because the kind decides the stock account.
"""

from django.core.exceptions import ValidationError

_GUARDS = {}


def register(model, field, in_use, message):
    """in_use(record as saved now) -> True when `field` may no longer change."""
    _GUARDS.setdefault(model, []).append((field, in_use, message))


def check(record):
    guards = _GUARDS.get(type(record), ())
    before = type(record)._base_manager.filter(pk=record.pk).first() if guards and record.pk else None
    if before is None:
        return
    problems = {field: message for field, in_use, message in guards
                if getattr(before, field) != getattr(record, field) and in_use(before)}
    if problems:
        raise ValidationError(problems)
