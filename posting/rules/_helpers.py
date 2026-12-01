"""Small helpers so each rule reads like an accounting entry."""

from ledger.services import Line


def dr(account, amount, event, description=""):
    return Line(account=account, debit=amount, cost_center=event.cost_center, description=description)


def cr(account, amount, event, description=""):
    return Line(account=account, credit=amount, cost_center=event.cost_center, description=description)
