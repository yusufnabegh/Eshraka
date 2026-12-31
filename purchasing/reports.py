from datetime import timedelta
from decimal import Decimal

from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.documents import Status
from core.reports import DAY, MONEY, PERCENT, QTY, Col, Report, choose, from_date, register, text, to_date

from .models import PurchaseOrder, Receipt, ReceiptLine, Supplier, SupplierDeposit, SupplierInvoice
from .services import compare_with_ledger

GROUP = _("Purchasing")
ORDERS, MONEYS = "purchasing.view_purchaseorder", "purchasing.view_supplierpayment"
ZERO = Decimal(0)


def link(doc):
    return reverse(f"admin:purchasing_{doc._meta.model_name}_change", args=[doc.pk])


def suppliers():
    return Supplier.objects.all()


def late_orders():
    return PurchaseOrder.objects.filter(status=Status.APPROVED, deliver_by__lt=timezone.localdate())


def open_rows(request, f):
    today = timezone.localdate()
    qs = PurchaseOrder.objects.filter(status=Status.APPROVED).select_related("supplier").prefetch_related("lines__item")
    if f.get("supplier"):
        qs = qs.filter(supplier=f["supplier"])
    rows = []
    for order in qs.order_by(F("deliver_by").asc(nulls_last=True), "id"):
        late = (today - order.deliver_by).days if order.deliver_by and order.deliver_by < today else None
        for line in order.lines.all():
            if line.to_receive:
                rows.append((order.number, order.supplier, line.item, line.quantity, line.received_quantity, line.to_receive,
                             order.deliver_by, str(late or ""), {"url": link(order), "level": "bad" if late else ""}))
    return rows


def price_rows(request, f):
    qs = ReceiptLine.objects.filter(document__status=Status.POSTED, quantity__gt=0).select_related(
        "order_line__item", "document__order__supplier")
    words = f.get("item")
    if words:
        qs = qs.filter(Q(order_line__item__code__icontains=words) | Q(order_line__item__old_code__iexact=words) | Q(order_line__item__name_ar__icontains=words))
    if f.get("supplier"):
        qs = qs.filter(document__order__supplier=f["supplier"])
    rows, before = [], {}
    for line in qs.order_by("document__date", "id"):
        item, price = line.order_line.item, line.order_line.unit_price
        old = before.get(item.pk)
        rows.append((line.document.date, item, line.document.order.supplier, line.quantity, price,
                     (price - old) * 100 / old if old else None))
        before[item.pk] = price
    return rows[::-1][:5000]


def ageing_rows(request, f):
    """What Eshraka owes each supplier, by how late it is."""
    today = timezone.localdate()
    table = {}
    for invoice in SupplierInvoice.objects.filter(status=Status.POSTED, paid__lt=F("total")).select_related("supplier"):
        late = (today - invoice.due_date).days
        slot = 0 if late <= 0 else 1 if late <= 30 else 2 if late <= 60 else 3 if late <= 90 else 4
        table.setdefault(invoice.supplier, [ZERO] * 5)[slot] += invoice.open_amount
    return [(s, *slots, sum(slots)) for s, slots in sorted(table.items(), key=lambda r: -sum(r[1]))]


def due_invoices(days=7):
    return SupplierInvoice.objects.filter(status=Status.POSTED, paid__lt=F("total"),
                                          due_date__lte=timezone.localdate() + timedelta(days=days))


def due_rows(request, f):
    qs = SupplierInvoice.objects.filter(status=Status.POSTED, paid__lt=F("total")).select_related("supplier")
    if f.get("end"):
        qs = qs.filter(due_date__lte=f["end"])
    today = timezone.localdate()
    return [(i.number, i.supplier, i.supplier_number, i.due_date, i.total, i.open_amount,
             {"url": link(i), "level": "bad" if i.due_date < today else ""}) for i in qs.order_by("due_date", "id")]


def statement_rows(request, f):
    """Every invoice and payment of one supplier with the running balance."""
    supplier = f.get("supplier")
    if not supplier:
        return []
    movements = [(i.date, 0, i.number, i.supplier_number, i.total, ZERO) for i in supplier.invoices.filter(status=Status.POSTED)]
    movements += [(p.date, 1, p.number, p.reference, ZERO, p.total) for p in supplier.payments.filter(status=Status.POSTED)]
    # Credits an invoice took from a deposit are not repeated: the deposit itself is on the statement.
    for d in SupplierDeposit.objects.filter(order__supplier=supplier, status=Status.POSTED):
        movements.append((d.date, 1, d.number, d.reference, ZERO, d.amount - d.returned))
    rows, balance = [], ZERO
    for day, _order, number, reference, invoiced, paid in sorted(movements):
        balance += invoiced - paid
        rows.append((day, number, reference, invoiced, paid, balance))
    return rows


def deposit_rows(request, f):
    """Money suppliers still hold. Red when its order is finished, so it must come back."""
    qs = SupplierDeposit.objects.filter(status=Status.POSTED, amount__gt=F("used") + F("returned")).select_related("order__supplier")
    return [(d.number, d.order.number, d.order.supplier, d.date, d.amount, d.used, d.open_amount,
             {"url": link(d), "level": "bad" if stranded(d.order) else ""}) for d in qs.order_by("date", "id")]


def stranded(order):
    """No goods and no invoice will come any more on this order."""
    return order.status != Status.APPROVED and not any(l.received_quantity > l.invoiced_quantity for l in order.lines.all())


def performance_rows(request, f):
    qs = Receipt.objects.filter(status=Status.POSTED).select_related("order__supplier")
    if f.get("start"):
        qs = qs.filter(date__gte=f["start"])
    if f.get("end"):
        qs = qs.filter(date__lte=f["end"])
    table = {}
    for receipt in qs:
        row = table.setdefault(receipt.order.supplier, [0, 0, 0, ZERO])
        row[0] += 1
        row[3] += receipt.total_value
        if receipt.order.deliver_by:
            row[1] += 1
            row[2] += receipt.date <= receipt.order.deliver_by
    return [(s, n, Decimal(ok * 100) / dated if dated else None, value) for s, (n, dated, ok, value) in
            sorted(table.items(), key=lambda r: -r[1][3])]


def ledger_rows(request, f):
    return [(a, docs, books, docs - books, {"level": "bad" if docs != books else "good"}) for a, docs, books in compare_with_ledger()]


def in_a_month():
    return timezone.localdate() + timedelta(days=30)


register(
    Report("open-orders", _("Goods still to arrive"), GROUP, ORDERS, "purchasing",
           [Col(_("purchase order")), Col(_("supplier")), Col(_("item")), Col(_("quantity"), QTY), Col(_("received"), QTY),
            Col(_("still to come"), QTY), Col(_("deliver by"), DAY), Col(_("days late"))], open_rows,
           {"supplier": choose(_("supplier"), suppliers)}),
    Report("price-history", _("Price history by item"), GROUP, MONEYS, "purchasing",
           [Col(_("date"), DAY), Col(_("item")), Col(_("supplier")), Col(_("quantity"), QTY),
            Col(_("price per unit, before VAT"), MONEY), Col(_("change since last time"), PERCENT)], price_rows,
           {"item": text(_("item")), "supplier": choose(_("supplier"), suppliers)}),
    Report("supplier-ageing", _("What we owe suppliers, by age"), GROUP, MONEYS, "purchasing",
           [Col(_("supplier")), Col(_("not due yet"), MONEY, total=True), Col(_("1 to 30 days late"), MONEY, total=True),
            Col(_("31 to 60 days late"), MONEY, total=True), Col(_("61 to 90 days late"), MONEY, total=True),
            Col(_("over 90 days late"), MONEY, total=True), Col(_("total"), MONEY, total=True)], ageing_rows),
    Report("payment-plan", _("Payment plan"), GROUP, MONEYS, "purchasing",
           [Col(_("supplier invoice")), Col(_("supplier")), Col(_("supplier's invoice number")), Col(_("due date"), DAY),
            Col(_("total"), MONEY), Col(_("left to pay"), MONEY, total=True)], due_rows,
           {"end": to_date(_("Due up to"), in_a_month)}),
    Report("open-deposits", _("Deposits held by suppliers"), GROUP, MONEYS, "purchasing",
           [Col(_("supplier deposit")), Col(_("purchase order")), Col(_("supplier")), Col(_("date"), DAY),
            Col(_("amount"), MONEY), Col(_("taken off invoices"), MONEY), Col(_("not used yet"), MONEY, total=True)],
           deposit_rows, help=_("Red: the order is finished, so ask the supplier to return the money.")),
    Report("supplier-statement", _("Supplier statement"), GROUP, MONEYS, "purchasing",
           [Col(_("date"), DAY), Col(_("document")), Col(_("reference")), Col(_("invoiced"), MONEY, total=True),
            Col(_("paid"), MONEY, total=True), Col(_("balance"), MONEY)], statement_rows,
           {"supplier": choose(_("supplier"), suppliers)}, help=_("Choose a supplier.")),
    Report("supplier-performance", _("Supplier performance"), GROUP, MONEYS, "purchasing",
           [Col(_("supplier")), Col(_("receipts")), Col(_("on time"), PERCENT), Col(_("value"), MONEY, total=True)],
           performance_rows, {"start": from_date(), "end": to_date()}),
    Report("purchasing-vs-ledger", _("Suppliers compared with the accounts"), GROUP, MONEYS, "purchasing",
           [Col(_("account")), Col(_("documents"), MONEY), Col(_("account balance"), MONEY), Col(_("difference"), MONEY)],
           ledger_rows, help=_("The difference must always be zero.")),
)
