"""The home screen: a few numbers and the list of things that need action.
Modules register cards and exceptions; each person sees only what their role
may see."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Card:
    key: str
    label: object
    perm: str
    module: str
    func: object        # func(user) -> (text, url)


@dataclass(frozen=True)
class Alert:
    """One line on the exceptions list; hidden while its count is zero."""

    key: str
    label: object
    perm: str
    module: str
    func: object        # func(user) -> (count, url)
    urgent: bool = False


_CARDS, _ALERTS = {}, {}


def register(*items):
    for item in items:
        (_CARDS if isinstance(item, Card) else _ALERTS)[item.key] = item


def for_user(user, module=None):
    """All cards and exceptions, or only those of one module."""
    from features.registry import is_enabled

    def allowed(item):
        return (module is None or (item.module or "core") == module) and user.has_perm(item.perm) and (not item.module or is_enabled(item.module))

    cards = []
    for card in filter(allowed, _CARDS.values()):
        text, url = card.func(user)
        cards.append({"key": card.key, "label": card.label, "text": text, "url": url})
    alerts = []
    for alert in filter(allowed, _ALERTS.values()):
        count, url = alert.func(user)
        if count:
            alerts.append({"key": alert.key, "label": alert.label, "count": count, "url": url, "urgent": alert.urgent})
    alerts.sort(key=lambda a: not a["urgent"])
    return cards, alerts
