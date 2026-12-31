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
    withheld = e.amount("withheld", required=False)
    source = "cash" if e.options.get("method") == "cash" else "bank"
    return [dr(acc("payables"), amount, e), cr(acc(source), amount - withheld, e),
            cr(acc("withholding_tax"), withheld, e)]


@rule("purchase.invoice_matched", required=("net",),
      description="Invoice matched to order and receipt: clears 'received not invoiced'; price differences and transport "
                  "go to the stock they belong to, or to cost when it has been used")
def invoice_matched(e, acc):
    def of(name):
        return e.amount(name, required=False)

    total = of("net") + of("vat") + of("stock_up") - of("stock_down") + of("cost_up") - of("cost_down")
    stock = acc(e.options.get("stock", "inventory_raw"))
    difference = acc("purchase_price_difference")
    return [dr(acc("grni"), of("net"), e), dr(acc("vat_input"), of("vat"), e), dr(stock, of("stock_up"), e),
            cr(stock, of("stock_down"), e), dr(difference, of("cost_up"), e), cr(difference, of("cost_down"), e),
            cr(acc("payables"), total - of("deposit"), e), cr(acc("supplier_advances"), of("deposit"), e)]


@rule("purchase.deposit", required=("amount",), description="Deposit paid to a supplier before the goods arrive")
def deposit(e, acc):
    source = "cash" if e.options.get("method") == "cash" else "bank"
    return [dr(acc("supplier_advances"), e.amount("amount"), e), cr(acc(source), e.amount("amount"), e)]


@rule("purchase.deposit_returned", required=("amount",), description="The supplier gave back a deposit that was not used")
def deposit_returned(e, acc):
    source = "cash" if e.options.get("method") == "cash" else "bank"
    return [dr(acc(source), e.amount("amount"), e), cr(acc("supplier_advances"), e.amount("amount"), e)]
