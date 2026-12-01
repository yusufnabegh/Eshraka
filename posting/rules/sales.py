"""Sales: showroom and made-to-order invoices, cost of sales, deposits, receipts."""

from ..registry import rule
from ._helpers import cr, dr

REVENUE_BY_CHANNEL = {"showroom": "revenue_showroom", "made_to_order": "revenue_made_to_order"}


@rule("sales.invoice", required=("net",), description="Customer invoice: revenue and VAT owed to the tax authority")
def invoice(e, acc):
    net, vat = e.amount("net"), e.amount("vat", required=False)
    revenue = REVENUE_BY_CHANNEL.get(e.options.get("channel", "showroom"), "revenue_showroom")
    return [dr(acc("receivables"), net + vat, e), cr(acc(revenue), net, e), cr(acc("vat_output"), vat, e)]


@rule("sales.cost_of_goods", required=("cost",), description="The sold piece leaves stock at its cost")
def cost_of_goods(e, acc):
    cost = e.amount("cost")
    return [dr(acc("cogs"), cost, e), cr(acc("inventory_finished"), cost, e)]


@rule("sales.deposit_received", required=("amount",), description="Deposit received before production")
def deposit_received(e, acc):
    amount = e.amount("amount")
    source = "cash" if e.options.get("method") == "cash" else "bank"
    return [dr(acc(source), amount, e), cr(acc("customer_deposits"), amount, e)]


@rule("sales.deposit_applied", required=("amount",), description="Deposit deducted from the final invoice")
def deposit_applied(e, acc):
    amount = e.amount("amount")
    return [dr(acc("customer_deposits"), amount, e), cr(acc("receivables"), amount, e)]


@rule("sales.receipt", required=("amount",), description="Customer pays an invoice")
def receipt(e, acc):
    amount = e.amount("amount")
    source = "cash" if e.options.get("method") == "cash" else "bank"
    return [dr(acc(source), amount, e), cr(acc("receivables"), amount, e)]
