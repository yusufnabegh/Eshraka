"""Purchasing: goods received, supplier invoices, landed cost, payments."""

from ..registry import rule
from ._helpers import cr, dr


@rule("purchase.goods_received", required=("cost",),
      description="Storekeeper receives goods: stock up, owed to supplier until the invoice arrives")
def goods_received(e, acc):
    cost = e.amount("cost")
    return [dr(acc(e.options.get("stock", "inventory_raw")), cost, e), cr(acc("grni"), cost, e)]


@rule("purchase.supplier_invoice", required=("net",),
      description="Supplier invoice matched to a receipt: clears 'received not invoiced', adds VAT, owes the supplier")
def supplier_invoice(e, acc):
    net, vat = e.amount("net"), e.amount("vat", required=False)
    return [dr(acc("grni"), net, e), dr(acc("vat_input"), vat, e), cr(acc("payables"), net + vat, e)]


@rule("purchase.landed_cost", required=("cost",),
      description="Freight and customs on imports are added to the cost of the stock")
def landed_cost(e, acc):
    cost = e.amount("cost")
    return [dr(acc("inventory_raw"), cost, e), cr(acc("payables"), cost, e)]


@rule("purchase.payment", required=("amount",), description="Paying a supplier from the bank")
def payment(e, acc):
    amount = e.amount("amount")
    source = "cash" if e.options.get("method") == "cash" else "bank"
    return [dr(acc("payables"), amount, e), cr(acc(source), amount, e)]
