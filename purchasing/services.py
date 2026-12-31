"""Purchasing services: every control of the purchasing chain is here."""

from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from core.documents import Status
from core.models import CompanySettings, Warehouse
from core.workflow import WorkflowError, move
from inventory import services as stock
from inventory.models import STOCK_ACCOUNT, ZERO, StockBalance, StockMove
from inventory.services import check_date, fmt, money
from posting.events import BusinessEvent
from posting.service import publish, reverse_event

from .models import (DepositUse, InvoiceLine, OrderLine, PaymentLine, PurchaseOrder, PurchaseRequest, Receipt, ReceiptLine, RequestLine, Supplier,
                     SupplierDeposit, SupplierInvoice, SupplierPayment)

LEVELS = ["purchasing", "manager", "owner"]
PERMS = ["approve_up_to_first_limit", "approve_up_to_second_limit", "approve_any_amount"]


class PurchasingError(WorkflowError):
    pass


def percent(value, rate):
    return value * (100 + rate) / 100


def record(doc, *fields):
    """Save totals the system worked out on a document that has left draft."""
    doc._by_workflow = True
    try:
        doc.save(update_fields=fields)
    finally:
        doc._by_workflow = False


def lines_of(doc, *related):
    lines = list(doc.lines.select_related(*related).order_by("id"))
    if not lines:
        raise PurchasingError(_("Add at least one line first."))
    return lines


def last_price(item):
    """Last price paid per purchase unit, else the average cost, else the item card."""
    line = OrderLine.objects.filter(item=item, received_quantity__gt=0, unit_price__gt=0).order_by("-document__date", "-id").first()
    if line:
        return (line.unit_price / line.factor * item.purchase_factor).quantize(Decimal("0.0001"))
    balance = StockBalance.objects.filter(item=item, warehouse__kind=Warehouse.Kind.RAW, value__gt=0).first()
    unit = balance.average_cost if balance else item.purchase_price
    return (unit * item.purchase_factor).quantize(Decimal("0.0001")) if unit else None


def check_level(user, level):
    """A higher level may always approve what a lower level may."""
    if not any(user.has_perm(f"purchasing.{perm}") for perm in PERMS[LEVELS.index(level):]):
        raise PurchasingError({
            "purchasing": _("This amount is approved by the purchasing officer, the factory manager, the accountant or the owner."),
            "manager": _("This amount is approved by the factory manager, the accountant or the owner."),
            "owner": _("This amount is approved by the owner."),
        }[level])


# Requests -------------------------------------------------------------------

def submit_request(doc, user, reason):
    lines = lines_of(doc, "item")
    if not doc.for_stock and doc.cost_center_id is None:
        raise PurchasingError(_("Choose the job order, project or cost centre, or tick that it is for the store."))
    if doc.for_stock and doc.cost_center_id:
        raise PurchasingError(_("Choose either the store or a job order, project or cost centre, not both."))
    if doc.cost_center_id and not doc.cost_center.active:
        raise PurchasingError(_("%(cc)s is closed.") % {"cc": doc.cost_center})
    total, unknown = ZERO, []
    for line in lines:
        line.estimated_price = last_price(line.item)
        line.save()
        if line.estimated_price is None:
            unknown.append(line.item.code)
        else:
            total += money(line.quantity * line.estimated_price)
    level = CompanySettings.load().approver_level(total)
    note = ""
    if unknown:
        # Nobody knows what it will cost, so the smallest approval level is not enough.
        level = max(level, "manager", key=LEVELS.index)
        note = _("No price is known for: %(codes)s") % {"codes": ", ".join(unknown[:20])}
    doc.estimated_total, doc.approval_level = total, level
    move(doc, Status.SUBMITTED, note=note)


def approve_request(doc, user, reason):
    check_level(user, doc.approval_level)
    move(doc, Status.APPROVED, user, stamp="approved")


def fill_reorder(doc, user, reason):
    """Add every item below its reorder level that is not already on the way."""
    from inventory.reports import reorder_list

    present = set(doc.lines.values_list("item_id", flat=True))
    added = 0
    for item, on_hand, level in reorder_list():
        coming = sum((line.to_receive * line.factor for line in OrderLine.objects.filter(
            item=item, document__status=Status.APPROVED)), ZERO)
        asked = sum((max(line.quantity - line.ordered, ZERO) * item.purchase_factor for line in RequestLine.objects.filter(
            item=item, document__status__in=[Status.SUBMITTED, Status.APPROVED])), ZERO)
        missing = level - on_hand - coming - asked
        if missing <= 0 or item.pk in present:
            continue
        packs = (missing / item.purchase_factor).to_integral_value(rounding="ROUND_CEILING")
        RequestLine.objects.create(document=doc, item=item, quantity=packs)
        added += 1
    if not added:
        return _("No item needs reordering, or it has already been requested.")
    return _("%(n)d items added.") % {"n": added}


def order_from_request(doc, user, reason):
    order = PurchaseOrder(created_by=user, warehouse=Warehouse.objects.filter(kind=Warehouse.Kind.RAW, active=True).first(),
                          deliver_by=doc.needed_by)
    order.save()
    for line in doc.lines.select_related("item"):
        left = line.quantity - line.ordered
        if left > 0:
            OrderLine.objects.create(document=order, item=line.item, quantity=left, unit_price=line.estimated_price,
                                     request_line=line)
    if not order.lines.exists():
        raise PurchasingError(_("Everything on this request has been ordered."))
    doc.go_to = order


def _refresh_requests(order):
    """A request closes once all of it is ordered, and opens again if an order is cancelled."""
    ids = order.lines.exclude(request_line=None).values_list("request_line__document", flat=True).distinct()
    for request in PurchaseRequest.objects.select_for_update().filter(pk__in=list(ids)):
        done = all(line.ordered >= line.quantity for line in request.lines.all())
        if done and request.status == Status.APPROVED:
            move(request, Status.CLOSED)
        elif not done and request.status == Status.CLOSED:
            move(request, Status.APPROVED)


# Orders ---------------------------------------------------------------------

def _covered_by_requests(lines, total, tolerance):
    """True when someone already approved buying this: same item, no more than
    requested, near the estimated price, and at a high enough level."""
    if lines[0].document.deposit_percent:
        return False   # nobody has agreed yet to pay before the goods arrive
    highest = -1
    wanted = {}
    for line in lines:
        source = line.request_line
        if source is None or source.item_id != line.item_id or source.document.status not in (Status.APPROVED, Status.CLOSED) \
                or not source.estimated_price or line.unit_price > percent(source.estimated_price, tolerance):
            return False
        wanted[source] = wanted.get(source, ZERO) + line.quantity
        highest = max(highest, LEVELS.index(source.document.approval_level))
    if any(source.ordered + quantity > source.quantity for source, quantity in wanted.items()):
        return False
    return LEVELS.index(CompanySettings.load().approver_level(total)) <= highest


def confirm_order(doc, user, reason):
    settings = CompanySettings.load()
    lines = lines_of(doc, "item", "request_line__document")
    # Lock the requests, so two orders cannot use the same request line at the same moment.
    list(PurchaseRequest.objects.select_for_update().filter(
        pk__in=[l.request_line.document_id for l in lines if l.request_line_id]).order_by("pk"))
    check_date(doc.date)
    if doc.supplier_id is None or doc.warehouse_id is None:
        raise PurchasingError(_("Choose the supplier and the warehouse."))
    if not (doc.supplier.approved and doc.supplier.active):
        raise PurchasingError(_("%(s)s is not an approved supplier.") % {"s": doc.supplier})
    seen, total = set(), ZERO
    for line in lines:
        if line.item_id in seen:
            raise PurchasingError(_("%(item)s is on the order twice.") % {"item": line.item})
        seen.add(line.item_id)
        if not line.unit_price:
            raise PurchasingError(_("%(item)s: enter the price.") % {"item": line.item})
        before = last_price(line.item)
        if before and line.unit_price > percent(before, settings.price_tolerance_percent) and not line.price_reason.strip():
            raise PurchasingError(_("%(item)s: the price %(new)s is more than %(p)s%% above the last price %(old)s. Write the reason.") % {
                "item": line.item, "new": fmt(line.unit_price), "old": fmt(before), "p": fmt(settings.price_tolerance_percent)})
        line.factor = line.item.purchase_factor
        line.save()
        total += money(line.quantity * line.unit_price)
    doc.net_total = total
    if doc.store_receipt_id:
        _same_as_received(doc, lines)
    if _covered_by_requests(lines, total, settings.price_tolerance_percent):
        move(doc, Status.APPROVED, user, stamp="approved", note=_("Covered by approved requests."))
        _refresh_requests(doc)
        return None
    move(doc, Status.SUBMITTED, note="")
    _refresh_requests(doc)
    return _("%(doc)s is not fully covered by approved requests, so it needs approval first.") % {"doc": doc.number}


def approve_order(doc, user, reason):
    # The officer writes orders, so an order without a request needs at least a manager.
    check_level(user, max(CompanySettings.load().approver_level(doc.net_total), "manager", key=LEVELS.index))
    if not (doc.supplier.approved and doc.supplier.active):
        raise PurchasingError(_("%(s)s is not an approved supplier.") % {"s": doc.supplier})
    move(doc, Status.APPROVED, user, stamp="approved")
    if doc.store_receipt_id:
        _take_over(doc)


def send_order_back(doc, user, reason):
    move(doc, Status.DRAFT, note=reason)
    _refresh_requests(doc)


def cancel_order(doc, user, reason):
    if doc.lines.filter(received_quantity__gt=0).exists():
        raise PurchasingError(_("Goods were received on this order. Close it instead."))
    if any(d.status == Status.SUBMITTED or d.open_amount for d in doc.deposits.all()):
        raise PurchasingError(_("A deposit was paid on this order. Record its return by the supplier first."))
    move(doc, Status.CANCELLED, note=reason)
    _refresh_requests(doc)


def close_order(doc, user, reason):
    move(doc, Status.CLOSED, note=reason)


# Goods receipts made before purchasing was switched on ------------------------

def order_from_store_receipt(doc, user, reason):
    """A draft becomes an order and is received there. A posted one stays in
    stock as it is; the order only makes it possible to enter the invoice."""
    order = PurchaseOrder.objects.filter(store_receipt=doc).first()
    if order is None:
        name = doc.party.strip()
        order = PurchaseOrder(
            created_by=user, warehouse=doc.warehouse, store_receipt=doc if doc.status == Status.POSTED else None,
            supplier=Supplier.objects.filter(name_ar__iexact=name, approved=True, active=True).first() if name else None,
            notes=" - ".join(t for t in (doc.number, name, doc.paper_number) if t))
        order.save()
        for item, (quantity, value, priced) in _received_items(doc).items():
            packs = (quantity / item.purchase_factor).quantize(Decimal("0.0001"))
            OrderLine.objects.create(document=order, item=item, quantity=packs,
                                     unit_price=(value / packs).quantize(Decimal("0.0001")) if priced and packs else None)
        if not order.lines.exists():
            raise PurchasingError(_("Add at least one line first."))
        if doc.status == Status.DRAFT:
            move(doc, Status.CANCELLED, note=_("Moved to purchase order %(doc)s.") % {"doc": order.number})
    doc.go_to = order


def _received_items(doc):
    items = {}
    for line in doc.lines.select_related("item").order_by("id"):
        if line.quantity:
            quantity, value, priced = items.get(line.item, (ZERO, ZERO, True))
            worth = line.value if line.value is not None else money(line.quantity * (line.unit_cost or 0))
            items[line.item] = quantity + line.quantity, value + worth, priced and line.unit_cost is not None
    return items


def _same_as_received(doc, lines):
    received = {item.pk: quantity for item, (quantity, _v, _p) in _received_items(doc.store_receipt).items()}
    ordered = {line.item_id: line.quantity * line.factor for line in lines}
    # A quantity in boxes may be rounded in its last decimal.
    if doc.warehouse_id != doc.store_receipt.warehouse_id or set(received) != set(ordered) or any(
            abs(received[pk] - ordered[pk]) > Decimal("0.01") for pk in received):
        raise PurchasingError(_("Items, quantities and warehouse must stay as received on %(doc)s.") % {
            "doc": doc.store_receipt.number})


def _take_over(doc):
    receipt = type(doc.store_receipt).objects.select_for_update().get(pk=doc.store_receipt_id)
    if receipt.status != Status.POSTED:
        raise PurchasingError(_("%(doc)s is not open for receiving.") % {"doc": receipt.number})
    items = _received_items(receipt)
    for line in doc.lines.select_related("item"):
        line.received_quantity, line.received_value = line.quantity, items[line.item][1]
        line.system_save(update_fields=["received_quantity", "received_value"])
    move(doc, Status.CLOSED)


def reverse_store_receipt(doc, user, reason):
    order = PurchaseOrder.objects.select_for_update().filter(store_receipt=doc).first()
    if order and order.status == Status.CLOSED:
        for line in order.lines.select_related("item"):
            if line.invoiced_quantity:
                raise PurchasingError(_("%(item)s was already invoiced. Reverse the invoice first.") % {"item": line.item})
            line.received_quantity = line.received_value = ZERO
            line.system_save(update_fields=["received_quantity", "received_value"])
        move(order, Status.CANCELLED, note=reason)
    stock.reverse_document(doc, user, reason)


# Receipts -------------------------------------------------------------------

def receive_order(doc, user, reason):
    draft = doc.receipts.filter(status=Status.DRAFT).first()
    if draft is None:
        draft = Receipt.objects.create(order=doc, created_by=user)
        for line in doc.lines.all():
            if line.to_receive > 0:
                # Left empty on purpose: the storekeeper writes what was counted.
                ReceiptLine.objects.create(document=draft, order_line=line)
    doc.go_to = draft


def post_receipt(doc, user, reason):
    order = PurchaseOrder.objects.select_for_update().get(pk=doc.order_id)
    if order.status != Status.APPROVED:
        raise PurchasingError(_("%(doc)s is not open for receiving.") % {"doc": order.number})
    check_date(doc.date)
    if not doc.delivery_note.strip():
        raise PurchasingError(_("Write the supplier's delivery note number."))
    allowed = CompanySettings.load().receipt_tolerance_percent
    lines = lines_of(doc)
    if any(line.quantity is None for line in lines):
        raise PurchasingError(_("Write the counted quantity on every line (0 if it did not arrive)."))
    if not any(line.quantity for line in lines):
        raise PurchasingError(_("Nothing was received on this document."))
    move(doc, Status.POSTED, user, stamp="posted")
    total = ZERO
    order_lines = {l.pk: l for l in order.lines.select_for_update(of=("self",)).select_related("item").order_by("item_id")}
    counted = {line.order_line_id: line for line in lines}
    for pk, ordered in order_lines.items():
        line = counted.get(pk)
        if line is None or not line.quantity:
            continue
        now = ordered.received_quantity + line.quantity
        if now > percent(ordered.quantity, allowed):
            raise PurchasingError(_("%(item)s: %(now)s received in total is more than the %(ordered)s ordered plus %(p)s%%.") % {
                "item": ordered.item, "now": fmt(now), "ordered": fmt(ordered.quantity), "p": fmt(allowed)})
        value = money(line.quantity * ordered.unit_price)
        stock.stock_in(ordered.item, order.warehouse, line.quantity * ordered.factor, value, date=doc.date, kind="RCV",
                       document=doc.number)
        line.value = value
        line.system_save(update_fields=["value"])
        ordered.received_quantity, ordered.received_value = now, ordered.received_value + value
        ordered.system_save(update_fields=["received_quantity", "received_value"])
        total += value
    doc.total_value = total
    record(doc, "total_value")
    if total:
        publish(BusinessEvent("purchase.goods_received", doc.date, doc.number, {"cost": total}, reference=order.number,
                              memo=f"{doc._meta.verbose_name} {doc.number}: {order.supplier.name_ar}",
                              options={"stock": STOCK_ACCOUNT[order.warehouse.kind]}), user)
    if all(l.to_receive == 0 for l in order_lines.values()):
        move(order, Status.CLOSED)


def reverse_receipt(doc, user, reason):
    order = PurchaseOrder.objects.select_for_update().get(pk=doc.order_id)
    for line in doc.lines.filter(quantity__gt=0).select_related("order_line__item"):
        ordered = line.order_line
        if ordered.received_quantity - line.quantity < ordered.invoiced_quantity:
            raise PurchasingError(_("%(item)s was already invoiced. Reverse the invoice first.") % {"item": ordered.item})
        ordered.received_quantity -= line.quantity
        ordered.received_value -= line.value
        ordered.system_save(update_fields=["received_quantity", "received_value"])
    stock.reverse_document(doc, user, reason)
    if order.status == Status.CLOSED:
        move(order, Status.APPROVED)


# Supplier invoices ------------------------------------------------------------

def invoice_order(doc, user, reason):
    draft = doc.invoices.filter(status=Status.DRAFT).first()
    if draft is None:
        draft = SupplierInvoice(order=doc, supplier=doc.supplier, created_by=user)
        draft.save()
        net = ZERO
        for line in doc.lines.all():
            left = line.received_quantity - line.invoiced_quantity
            if left > 0:
                InvoiceLine.objects.create(document=draft, order_line=line, quantity=left, unit_price=line.unit_price)
                net += money(left * line.unit_price)
        if not draft.lines.exists():
            raise PurchasingError(_("Everything received on this order has been invoiced. Record the receipt first."))
        draft.vat = money(net * doc.vat_rate / 100)
        draft.save()
    doc.go_to = draft


def _invoice_lines(doc):
    """The order lines are locked, and the arithmetic of the paper is checked."""
    order = PurchaseOrder.objects.select_for_update().get(pk=doc.order_id)
    lines = [l for l in lines_of(doc) if l.quantity]
    if not lines:
        raise PurchasingError(_("Add at least one line first."))
    order_lines = {l.pk: l for l in order.lines.select_for_update(of=("self",)).select_related("item").order_by("item_id")}
    net = ZERO
    for line in lines:
        line.order_line = ordered = order_lines[line.order_line_id]
        left = ordered.received_quantity - ordered.invoiced_quantity
        if line.quantity > left:
            raise PurchasingError(_("%(item)s: the invoice has %(q)s but only %(left)s were received and not yet invoiced.") % {
                "item": ordered.item, "q": fmt(line.quantity), "left": fmt(left)})
        net += money(line.quantity * line.unit_price)
    lines.sort(key=lambda l: l.order_line.item_id)
    return order, lines, net


def check_invoice(doc):
    check_date(doc.date)
    if not doc.supplier_number:
        raise PurchasingError(_("Write the supplier's invoice number."))
    Supplier.objects.select_for_update().get(pk=doc.supplier_id)   # two people entering the same paper at once
    same = SupplierInvoice.objects.filter(supplier=doc.supplier, supplier_number=doc.supplier_number,
                                          status__in=SupplierInvoice.LIVE).exclude(pk=doc.pk).first()
    if same:
        raise PurchasingError(_("Invoice %(n)s from this supplier was already entered as %(doc)s.") % {
            "n": doc.supplier_number, "doc": same.number})
    order, lines, net = _invoice_lines(doc)
    total = net + doc.extra_cost + doc.vat
    if doc.paper_total is None:
        raise PurchasingError(_("Write the total on the paper invoice."))
    if doc.paper_total != total:
        raise PurchasingError(_("The lines, transport and VAT add up to %(sum)s, but the paper invoice says %(paper)s.") % {
            "sum": f"{total:,.2f}", "paper": f"{doc.paper_total:,.2f}"})
    if doc.vat > money((net + doc.extra_cost) * CompanySettings.load().vat_rate / 100) + 1:
        raise PurchasingError(_("The VAT is higher than the standard rate allows."))
    return order, lines, net, total


def differences(doc, lines, net):
    """Where the invoice and the order disagree by more than the tolerance."""
    tolerance = CompanySettings.load().match_tolerance_percent
    found = []
    for line in lines:
        agreed = line.order_line.unit_price
        if abs(line.unit_price - agreed) * 100 > tolerance * agreed:
            found.append(_("%(item)s: invoice price %(new)s, order price %(old)s.") % {
                "item": line.order_line.item, "new": fmt(line.unit_price), "old": fmt(agreed)})
    if doc.extra_cost * 100 > tolerance * net:
        # Extra cost is not on the order, so nobody has agreed to it yet.
        found.append(_("Transport, customs and loading of %(x)s are not on the order.") % {"x": f"{doc.extra_cost:,.2f}"})
    return found


def post_or_explain(doc, user, reason):
    _order, lines, net, total = check_invoice(doc)
    doc.total = total
    found = differences(doc, lines, net)
    if found:
        move(doc, Status.SUBMITTED, note="\n".join(found))
        return _("%(doc)s does not match the order. The purchasing officer must explain it: %(why)s") % {
            "doc": doc.number, "why": " ".join(found)}
    post_invoice(doc, user)


def difference_value(doc):
    """Added up without netting, so a dearer item cannot hide behind a cheaper one."""
    return doc.extra_cost + sum((abs(money(l.quantity * l.unit_price) - money(l.quantity * l.order_line.unit_price))
                                 for l in doc.lines.select_related("order_line")), ZERO)


def accept_difference(doc, user, reason):
    # A small difference is explained by the officer, a large one by a manager or the owner.
    level = CompanySettings.load().approver_level(difference_value(doc))
    if level != "purchasing":
        check_level(user, level)
    move(doc, Status.APPROVED, user, stamp="approved", note=f"{doc.approval_note}\n{reason}")


def post_accepted(doc, user, reason):
    post_invoice(doc, user)


def post_invoice(doc, user):
    order, lines, net, total = check_invoice(doc)
    move(doc, Status.POSTED, user, stamp="posted")
    cleared = up_stock = down_stock = up_cost = down_cost = ZERO
    extra_left, basis = doc.extra_cost, net
    for i, line in enumerate(lines):
        ordered = line.order_line
        value = money(line.quantity * line.unit_price)
        left_quantity = ordered.received_quantity - ordered.invoiced_quantity
        left_value = ordered.received_value - ordered.invoiced_value
        # The last piece settles whatever is left, so "received not invoiced" always ends at zero.
        settles = left_value if line.quantity == left_quantity else money(left_value * line.quantity / left_quantity)
        extra = extra_left if i == len(lines) - 1 else (money(doc.extra_cost * value / basis) if basis else ZERO)
        extra_left -= extra
        change = value - settles + extra
        in_stock = stock.adjust_value(ordered.item, order.warehouse, change, line.quantity * ordered.factor,
                                      date=doc.date, kind="PINV", document=doc.number)
        used = change - in_stock
        up_stock, down_stock = up_stock + max(in_stock, ZERO), down_stock + max(-in_stock, ZERO)
        up_cost, down_cost = up_cost + max(used, ZERO), down_cost + max(-used, ZERO)
        cleared += settles
        line.cleared_value = settles
        line.system_save(update_fields=["cleared_value"])
        ordered.invoiced_quantity += line.quantity
        ordered.invoiced_value += settles
        ordered.system_save(update_fields=["invoiced_quantity", "invoiced_value"])
    doc.total = total
    doc.deposit_used = doc.paid = _use_deposits(doc)
    record(doc, "total", "deposit_used", "paid")
    if total:
        publish(BusinessEvent("purchase.invoice_matched", doc.date, doc.number, {
            "net": cleared, "vat": doc.vat, "stock_up": up_stock, "stock_down": down_stock, "cost_up": up_cost,
            "cost_down": down_cost, "deposit": doc.deposit_used}, reference=doc.supplier_number,
            memo=f"{doc._meta.verbose_name} {doc.supplier_number}: {doc.supplier.name_ar}",
            options={"stock": STOCK_ACCOUNT[order.warehouse.kind]}), user)


def reverse_invoice(doc, user, reason):
    if doc.paid > doc.deposit_used:
        raise PurchasingError(_("This invoice has been paid. Reverse the payment first."))
    PurchaseOrder.objects.select_for_update().get(pk=doc.order_id)
    for line in doc.lines.filter(quantity__gt=0).select_related("order_line"):
        ordered = line.order_line
        ordered.invoiced_quantity -= line.quantity
        ordered.invoiced_value -= line.cleared_value
        ordered.system_save(update_fields=["invoiced_quantity", "invoiced_value"])
    for use in doc.deposit_uses.all():   # the money is free again for the corrected invoice
        deposit = SupplierDeposit.objects.select_for_update(of=("self",)).get(pk=use.deposit_id)
        deposit.used -= use.amount
        record(deposit, "used")
    doc.paid = doc.deposit_used = ZERO
    record(doc, "paid", "deposit_used")
    _reverse_invoice_value(doc, user, reason)
    move(doc, Status.REVERSED, note=reason)


def _reverse_invoice_value(doc, user, reason):
    """Take the price difference and transport out of the stock again. Material used
    since then has carried its share away, so that part goes to price differences."""
    day, number = stock._reversal_date(doc.date), f"{doc.number}/R"
    quantities = {l.order_line.item_id: l.quantity * l.order_line.factor for l in doc.lines.select_related("order_line")}
    up = down = ZERO
    for m in StockMove.objects.filter(document=doc.number).select_related("item", "warehouse").order_by("item_id"):
        carried_by = min(quantities[m.item_id], m.balance_quantity)
        gone = -m.value - stock.adjust_value(m.item, m.warehouse, -m.value, carried_by, date=day, kind="REV", document=number)
        up, down = up + max(-gone, ZERO), down + max(gone, ZERO)
    reverse_event(doc.number, user=user, date=day, memo=f"{number}: {reason}")
    if up or down:
        publish(BusinessEvent("purchase.invoice_matched", day, number, {
            "net": ZERO, "stock_up": up, "cost_down": up, "stock_down": down, "cost_up": down}, reference=doc.supplier_number,
            memo=f"{number}: {reason}", options={"stock": STOCK_ACCOUNT[doc.order.warehouse.kind]}), user)


# Deposits -------------------------------------------------------------------

def _use_deposits(invoice):
    """Take the open deposits of this order off the invoice, oldest first."""
    left = invoice.total
    for deposit in SupplierDeposit.objects.select_for_update(of=("self",)).filter(
            order_id=invoice.order_id, status=Status.POSTED).order_by("pk"):
        part = min(deposit.open_amount, left)
        if part > 0:
            deposit.used += part
            record(deposit, "used")
            DepositUse.objects.create(deposit=deposit, invoice=invoice, amount=part)
            left -= part
    return invoice.total - left


def deposit_room(order, but=None):
    """How much deposit may still be paid: the agreed part, and never more than what is still to be invoiced."""
    others = order.deposits.filter(status__in=[Status.SUBMITTED, Status.POSTED]).exclude(pk=but)
    paid = sum((d.amount - d.returned for d in others), ZERO)
    unused = sum((d.amount - d.returned - d.used for d in others), ZERO)
    invoiced = order.invoices.filter(status=Status.POSTED).aggregate(t=Sum("total"))["t"] or ZERO
    return max(min(money(order.with_vat * order.deposit_percent / 100) - paid, order.with_vat - invoiced - unused), ZERO)


def deposit_for_order(doc, user, reason):
    draft = doc.deposits.filter(status=Status.DRAFT).first()
    if draft is None:
        room = deposit_room(doc)
        if not room:
            raise PurchasingError(_("The agreed deposit has already been paid."))
        draft = SupplierDeposit.objects.create(order=doc, amount=room, created_by=user)
    doc.go_to = draft


def _check_deposit(doc):
    supplier = Supplier.objects.select_for_update().get(pk=doc.order.supplier_id)
    order = PurchaseOrder.objects.select_for_update().get(pk=doc.order_id)
    check_date(doc.date)
    if order.status != Status.APPROVED:
        raise PurchasingError(_("%(doc)s is no longer waiting for goods, so no deposit can be paid on it.") % {"doc": order.number})
    if not (supplier.approved and supplier.active):
        raise PurchasingError(_("%(s)s is not an approved supplier.") % {"s": supplier})
    if doc.method == doc.Method.BANK and not doc.reference.strip():
        raise PurchasingError(_("Write the transfer or cheque number."))
    room = deposit_room(order, but=doc.pk)
    if doc.amount > room:
        raise PurchasingError(_("The deposit agreed on %(doc)s allows only %(room)s more.") % {
            "doc": order.number, "room": f"{room:,.2f}"})
    return supplier


def post_or_approve_deposit(doc, user, reason):
    supplier = _check_deposit(doc)
    limit = CompanySettings.load().purchasing_officer_limit
    if doc.amount + recent_payments(supplier, doc) > limit:
        move(doc, Status.SUBMITTED, note=_("Above %(limit)s to this supplier within 7 days.") % {"limit": f"{limit:,.2f}"})
        return _("%(doc)s needs the owner's approval.") % {"doc": doc.number}
    _post_deposit(doc, user)


def approve_deposit(doc, user, reason):
    _check_deposit(doc)
    move(doc, Status.APPROVED, user, stamp="approved")
    _post_deposit(doc, user)


def _post_deposit(doc, user):
    move(doc, Status.POSTED, user, stamp="posted")
    publish(BusinessEvent("purchase.deposit", doc.date, doc.number, {"amount": doc.amount}, reference=doc.reference,
                          memo=f"{doc._meta.verbose_name} {doc.order.number}: {doc.order.supplier.name_ar}",
                          options={"method": doc.method}), user)


def return_deposit(doc, user, reason):
    amount = doc.open_amount
    doc.returned, doc.returns = amount, doc.returns + 1
    record(doc, "returned", "returns")
    day = timezone.localdate()
    check_date(day)
    publish(BusinessEvent("purchase.deposit_returned", day, f"{doc.number}/B{doc.returns}", {"amount": amount},
                          reference=doc.reference, memo=f"{doc.number}/B{doc.returns}: {reason}",
                          options={"method": doc.method}), user)


def undo_return(doc, user, reason):
    key = f"{doc.number}/B{doc.returns}"
    doc.returned = ZERO
    record(doc, "returned")
    reverse_event(key, user=user, date=stock._reversal_date(timezone.localdate()), memo=f"{key}/R: {reason}")


def reverse_deposit(doc, user, reason):
    if doc.used:
        raise PurchasingError(_("An invoice already used this deposit. Reverse the invoice first."))
    if doc.returned:
        raise PurchasingError(_("The supplier already returned this deposit. Undo the return first."))
    reverse_event(doc.number, user=user, date=stock._reversal_date(doc.date), memo=f"{doc.number}/R: {reason}")
    move(doc, Status.REVERSED, note=reason)


# Payments -------------------------------------------------------------------

def pay_invoice(doc, user, reason):
    draft = SupplierPayment.objects.filter(status=Status.DRAFT, lines__invoice=doc).first()
    if draft is None:
        draft = SupplierPayment.objects.create(supplier=doc.supplier, created_by=user)
        PaymentLine.objects.create(document=draft, invoice=doc, amount=doc.open_amount)
    doc.go_to = draft


def fill_due(doc, user, reason):
    present = set(doc.lines.values_list("invoice_id", flat=True))
    due = SupplierInvoice.objects.filter(supplier=doc.supplier, status=Status.POSTED, due_date__lte=doc.date,
                                         paid__lt=F("total")).exclude(pk__in=present).order_by("due_date", "id")
    for invoice in due:
        PaymentLine.objects.create(document=doc, invoice=invoice, amount=invoice.open_amount)
    return _("%(n)d due invoices added.") % {"n": len(due)}


def _check_payment(doc):
    check_date(doc.date)
    if doc.supplier_id is None or not (doc.supplier.approved and doc.supplier.active):
        raise PurchasingError(_("%(s)s is not an approved supplier.") % {"s": doc.supplier or "-"})
    if doc.method == doc.Method.BANK and not doc.reference.strip():
        raise PurchasingError(_("Write the transfer or cheque number."))
    lines = lines_of(doc)
    invoices = {i.pk: i for i in SupplierInvoice.objects.select_for_update(of=("self",)).filter(
        pk__in=[l.invoice_id for l in lines]).order_by("pk")}
    asked = {}
    for line in lines:
        invoice = invoices[line.invoice_id]
        if invoice.supplier_id != doc.supplier_id:
            raise PurchasingError(_("%(doc)s belongs to another supplier.") % {"doc": invoice.number})
        asked[invoice] = asked.get(invoice, ZERO) + line.amount
        if invoice.status != Status.POSTED or asked[invoice] > invoice.open_amount:
            raise PurchasingError(_("%(doc)s has only %(open)s left to pay.") % {
                "doc": invoice.number, "open": f"{invoice.open_amount:,.2f}"})
    total = sum(asked.values(), ZERO)
    if doc.withheld >= total:
        raise PurchasingError(_("The withholding tax must be less than the payment."))
    return asked, total


def recent_payments(supplier, doc):
    """Other payments and deposits to the same supplier in the last 7 days, so that a large
    payment cannot avoid approval by being split."""
    total = ZERO
    for model, path, field in ((SupplierPayment, "supplier", "total"), (SupplierDeposit, "order__supplier", "amount")):
        others = model.objects.filter(**{path: supplier}, status__in=[Status.SUBMITTED, Status.POSTED],
                                      date__gt=doc.date - timedelta(days=7), date__lt=doc.date + timedelta(days=7))
        if isinstance(doc, model):
            others = others.exclude(pk=doc.pk)
        total += others.aggregate(t=Sum(field))["t"] or ZERO
    return total


def post_or_approve_payment(doc, user, reason):
    # Lock the supplier: two payments entered at the same moment must see each other.
    if doc.supplier_id:
        Supplier.objects.select_for_update().get(pk=doc.supplier_id)
    _asked, total = _check_payment(doc)
    doc.total = total
    limit = CompanySettings.load().purchasing_officer_limit
    if total + recent_payments(doc.supplier, doc) > limit:
        move(doc, Status.SUBMITTED, note=_("Above %(limit)s to this supplier within 7 days.") % {"limit": f"{limit:,.2f}"})
        return _("%(doc)s needs the owner's approval.") % {"doc": doc.number}
    post_payment(doc, user)


def approve_payment(doc, user, reason):
    move(doc, Status.APPROVED, user, stamp="approved")
    post_payment(doc, user)


def post_payment(doc, user):
    asked, total = _check_payment(doc)
    doc.total = total
    move(doc, Status.POSTED, user, stamp="posted")
    for invoice, amount in asked.items():
        invoice.paid += amount
        record(invoice, "paid")
    publish(BusinessEvent("purchase.payment", doc.date, doc.number, {"amount": total, "withheld": doc.withheld},
                          reference=doc.reference, memo=f"{doc._meta.verbose_name} {doc.number}: {doc.supplier.name_ar}",
                          options={"method": doc.method}), user)


def reverse_payment(doc, user, reason):
    for line in doc.lines.all():
        invoice = SupplierInvoice.objects.select_for_update(of=("self",)).get(pk=line.invoice_id)
        invoice.paid -= line.amount
        record(invoice, "paid")
    reverse_event(doc.number, user=user, date=stock._reversal_date(doc.date), memo=f"{doc.number}/R: {reason}")
    move(doc, Status.REVERSED, note=reason)


# Control: documents = ledger ----------------------------------------------------

def compare_with_ledger():
    """(account, documents, ledger) for suppliers and for goods received not invoiced."""
    from ledger.services import balance
    from posting.models import AccountMapping

    owed = SupplierInvoice.objects.filter(status=Status.POSTED).aggregate(v=Sum(F("total") - F("paid")))["v"] or ZERO
    waiting = OrderLine.objects.aggregate(v=Sum(F("received_value") - F("invoiced_value")))["v"] or ZERO
    # Receipts made on the store screen before purchasing was switched on have no order.
    from inventory.models import GoodsReceipt

    waiting += GoodsReceipt.objects.filter(status=Status.POSTED).exclude(
        pk__in=PurchaseOrder.objects.filter(status=Status.CLOSED, store_receipt__isnull=False).values("store_receipt")).aggregate(v=Sum("total_value"))["v"] or ZERO
    deposits = SupplierDeposit.objects.filter(status=Status.POSTED).aggregate(
        v=Sum(F("amount") - F("used") - F("returned")))["v"] or ZERO
    rows = []
    for key, value in (("payables", owed), ("grni", waiting), ("supplier_advances", deposits)):
        account = AccountMapping.objects.select_related("account").get(key=key).account
        rows.append((account, value, balance(account)))
    return rows
