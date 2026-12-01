"""Interior design projects: direct expenses and milestone billing.
Every line carries the project's cost centre, so profit per project is exact."""

from ..registry import rule
from ._helpers import cr, dr


@rule("project.expense", required=("amount",), description="A direct project expense bought for the site")
def expense(e, acc):
    amount = e.amount("amount")
    source = {"cash": "cash", "bank": "bank"}.get(e.options.get("method"), "payables")
    return [dr(acc("project_costs"), amount, e), cr(acc(source), amount, e)]


@rule("project.billing", required=("net",), description="Milestone invoice to the project's client")
def billing(e, acc):
    net, vat = e.amount("net"), e.amount("vat", required=False)
    return [dr(acc("receivables"), net + vat, e), cr(acc("revenue_projects"), net, e), cr(acc("vat_output"), vat, e)]
