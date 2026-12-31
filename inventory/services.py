"""Stock services. Everything that changes stock goes through here."""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from core.documents import Status
from core.models import CompanySettings, CostCenter
from core.workflow import WorkflowError, move
from ledger.services import ensure_open
from posting.events import BusinessEvent
from posting.service import publish, reverse_event

from .hooks import approvals_needed
from .models import STOCK_ACCOUNT, ZERO, CostObjectMaterial, CountLine, StockBalance, StockDocument, StockMove

CENT = Decimal("0.01")
Type = StockDocument.Type
Use = CostObjectMaterial.Kind


class StockError(WorkflowError):
    pass


def money(value):
    return Decimal(value).quantize(CENT, ROUND_HALF_UP)


def fmt(number):
    return f"{number:,.4f}".rstrip("0").rstrip(".")


# Building blocks: also used by purchasing, production and sales ------------

def check_date(day):
    if day > timezone.localdate():
        raise StockError(_("The date cannot be in the future."))
    ensure_open(day)


def _locked_balance(item, warehouse):
    if warehouse.kind not in STOCK_ACCOUNT:
        raise StockError(_("%(wh)s does not hold stock.") % {"wh": warehouse})
    StockBalance.objects.get_or_create(item=item, warehouse=warehouse)
    return StockBalance.objects.select_for_update().get(item=item, warehouse=warehouse)


def _write(balance, quantity, value, *, date, kind, document, cost_center=None):
    balance.quantity += quantity
    balance.value += value
    balance.save()
    return StockMove.objects.create(
        item=balance.item, warehouse=balance.warehouse, date=date, quantity=quantity, value=value, kind=kind,
        document=document, cost_center=cost_center, balance_quantity=balance.quantity, balance_value=balance.value)


@transaction.atomic
def stock_in(item, warehouse, quantity, value, **details):
    balance = _locked_balance(item, warehouse)
    _write(balance, quantity, money(value), **details)
    return money(value)


@transaction.atomic
def stock_out(item, warehouse, quantity, **details):
    """Take stock out at moving average cost. Returns the value taken."""
    balance = _locked_balance(item, warehouse)
    if quantity > balance.quantity:
        raise StockError(_("Not enough stock of %(item)s in %(wh)s: %(have)s on hand, %(want)s asked.") % {
            "item": item, "wh": warehouse, "have": fmt(balance.quantity), "want": fmt(quantity)})
    # The last pieces take whatever value is left, so rounding never leaves value without stock.
    value = balance.value if quantity == balance.quantity else money(balance.value * quantity / balance.quantity)
    _write(balance, -quantity, -value, **details)
    return value


@transaction.atomic
def adjust_value(item, warehouse, value, quantity, **details):
    """The cost of `quantity` units turned out higher or lower than booked. What
    is still in stock takes its share; returns that share. The rest belongs to
    material that has already left, so the caller posts it as a cost."""
    balance = _locked_balance(item, warehouse)
    if not value or balance.quantity <= 0:
        return ZERO
    share = money(value * min(balance.quantity / quantity, Decimal(1)))
    share = max(share, -balance.value)
    if share:
        _write(balance, ZERO, share, **details)
    return share


def at_cost_object(cost_center, item):
    """Quantity and value of an item issued to a cost object and not yet accounted for."""
    total = CostObjectMaterial.objects.filter(cost_center=cost_center, item=item).aggregate(
        q=Sum("quantity"), v=Sum("value"))
    return total["q"] or ZERO, total["v"] or ZERO


def _to_cost_object(cost_center, item, quantity, value, kind, date, document):
    CostObjectMaterial.objects.create(cost_center=cost_center, item=item, quantity=quantity, value=value, kind=kind,
                                      date=date, document=document)


@transaction.atomic
def take_from_cost_object(cost_center, item, quantity, kind, date, document):
    """Material leaves a job or project (returned, offcut, scrapped, used). Returns its value."""
    CostCenter.objects.select_for_update().get(pk=cost_center.pk)
    have, value_left = at_cost_object(cost_center, item)
    if quantity > have:
        raise StockError(_("%(cc)s has only %(have)s of %(item)s not yet accounted for; %(want)s asked.") % {
            "cc": cost_center, "have": fmt(have), "item": item, "want": fmt(quantity)})
    value = value_left if quantity == have else money(value_left * quantity / have)
    _to_cost_object(cost_center, item, -quantity, -value, kind, date, document)
    return value


def cost_account(cost_center):
    """Where the cost of material issued to this cost object goes."""
    kind = cost_center.kind
    if kind == CostCenter.Kind.JOB:
        return "inventory_wip"
    if kind in (CostCenter.Kind.PROJECT, CostCenter.Kind.STAGE):
        return "project_costs"
    return "supplies_factory" if kind == CostCenter.Kind.FACTORY else "supplies_admin"


def _publish(doc, event_type, name, total, **options):
    if total > 0:   # stock without a price yet moves by quantity only
        publish(BusinessEvent(event_type, doc.date, doc.number, {name: total}, memo=f"{doc.get_type_display()} {doc.number}",
                              reference=doc.number, cost_center=doc.cost_center, options=options), doc.posted_by)


# Posting each document type --------------------------------------------------

def check_document(doc):
    """What must be right before any stock document can post or go for approval."""
    lines = list(doc.lines.select_related("item").order_by("item_id", "id"))   # fixed order: no deadlocks
    if not lines:
        raise StockError(_("Add at least one line first."))
    check_date(doc.date)
    needs_warehouse = doc.type != Type.SCRAP
    if needs_warehouse and doc.warehouse_id is None:
        raise StockError(_("Choose the warehouse."))
    if doc.type in (Type.ISSUE, Type.RETURN, Type.OFFCUT, Type.SCRAP):
        if doc.cost_center_id is None:
            raise StockError(_("Choose the job order, project or cost centre."))
        if not doc.cost_center.active:
            raise StockError(_("%(cc)s is closed.") % {"cc": doc.cost_center})
    if doc.type in (Type.TRANSFER, Type.REVALUE) and not doc.reason.strip():
        raise StockError(_("Write the reason first."))
    if doc.type == Type.TRANSFER and (doc.to_warehouse_id is None or doc.to_warehouse_id == doc.warehouse_id):
        raise StockError(_("Choose a different warehouse."))
    if doc.type == Type.OFFCUT:
        if doc.warehouse.kind != "scrap":
            raise StockError(_("Offcuts go to the scrap and offcuts warehouse."))
        if doc.cost_center.kind != CostCenter.Kind.JOB:
            raise StockError(_("Offcuts come back from a job order. Use a return to store for projects and cost centres."))
    if doc.type == Type.SCRAP and doc.cost_center.kind != CostCenter.Kind.JOB:
        raise StockError(_("Scrap notes are for job orders. Damaged stock is corrected with a stock count."))
    for line in lines:
        if line.quantity <= 0 and doc.type != Type.REVALUE:
            raise StockError(_("%(item)s: the quantity must be more than zero.") % {"item": line.item})
        if not line.item.active:
            raise StockError(_("%(item)s is not active.") % {"item": line.item})
        if doc.type in (Type.OPENING, Type.RECEIPT, Type.REVALUE) and line.unit_cost is None:
            raise StockError(_("%(item)s: enter the cost per unit (0 if it is not known yet).") % {"item": line.item})
        if doc.type == Type.OFFCUT and not line.piece_size:
            raise StockError(_("%(item)s: write the piece size.") % {"item": line.item})
        if doc.type == Type.SCRAP and not line.scrap_reason:
            raise StockError(_("%(item)s: choose the scrap reason.") % {"item": line.item})
    return lines


@transaction.atomic
def post_document(doc, user):
    lines = check_document(doc)
    move_status(doc, user)
    details = {"date": doc.date, "kind": doc.type, "document": doc.number, "cost_center": doc.cost_center}
    total = gain = loss = ZERO
    stock_key = STOCK_ACCOUNT[doc.warehouse.kind] if doc.warehouse_id else None
    for line in lines:
        item, quantity = line.item, line.quantity
        if doc.type in (Type.OPENING, Type.RECEIPT):
            value = stock_in(item, doc.warehouse, quantity, quantity * line.unit_cost, **details)
        elif doc.type == Type.ISSUE:
            value = stock_out(item, doc.warehouse, quantity, **details)
            _to_cost_object(doc.cost_center, item, quantity, value, Use.ISSUED, doc.date, doc.number)
        elif doc.type == Type.RETURN:
            value = take_from_cost_object(doc.cost_center, item, quantity, Use.RETURNED, doc.date, doc.number)
            stock_in(item, doc.warehouse, quantity, value, **details)
        elif doc.type == Type.OFFCUT:
            value = take_from_cost_object(doc.cost_center, item, quantity, Use.OFFCUT, doc.date, doc.number)
            stock_in(item, doc.warehouse, quantity, value, **details)
        elif doc.type == Type.SCRAP:
            value = take_from_cost_object(doc.cost_center, item, quantity, Use.SCRAP, doc.date, doc.number)
        elif doc.type == Type.TRANSFER:
            value = stock_out(item, doc.warehouse, quantity, **details)
            stock_in(item, doc.to_warehouse, quantity, value, **details)
        else:   # cost correction: same quantity, new value
            balance = _locked_balance(item, doc.warehouse)
            if balance.quantity <= 0:
                raise StockError(_("%(item)s has no stock in %(wh)s.") % {"item": item, "wh": doc.warehouse})
            value = money(balance.quantity * line.unit_cost) - balance.value
            _write(balance, ZERO, value, **details)
            gain, loss = gain + max(value, ZERO), loss + max(-value, ZERO)
        line.value = value
        line.system_save(update_fields=["value"])
        total += value
    if doc.type == Type.OPENING:
        _publish(doc, "stock.opening", "value", total, stock=stock_key)
    elif doc.type == Type.RECEIPT:
        _publish(doc, "purchase.goods_received", "cost", total, stock=stock_key)
    elif doc.type == Type.ISSUE:
        _publish(doc, "stock.issued", "cost", total, stock=stock_key, cost=cost_account(doc.cost_center))
    elif doc.type == Type.RETURN:
        _publish(doc, "stock.returned", "cost", total, stock=stock_key, cost=cost_account(doc.cost_center))
    elif doc.type == Type.OFFCUT:
        _publish(doc, "stock.offcuts_returned", "value", total)
    elif doc.type == Type.SCRAP:
        _publish(doc, "mfg.scrap", "value", total)
    elif doc.type == Type.TRANSFER:
        to_key = STOCK_ACCOUNT[doc.to_warehouse.kind]
        if to_key != stock_key:
            _publish(doc, "stock.transferred", "value", total, stock=stock_key, to=to_key)
    else:
        against = "opening_equity" if doc.is_opening_price else "stock_revaluation"
        _publish(doc, "stock.value_up", "value", gain, stock=stock_key, against=against)
        _publish(doc, "stock.value_down", "value", loss, stock=stock_key, against=against)
    doc.total_value = total
    doc._by_workflow = True
    doc.save(update_fields=["total_value"])
    doc._by_workflow = False


def move_status(doc, user):
    move(doc, Status.POSTED, user, stamp="posted")


def estimate(line):
    """What a line is worth now, for the person who approves it before it posts."""
    doc = line.document
    if doc.type == Type.SCRAP:
        have, value = at_cost_object(doc.cost_center, line.item)
    else:
        b = StockBalance.objects.filter(item=line.item, warehouse=doc.warehouse).first()
        have, value = (b.quantity, b.value) if b else (ZERO, ZERO)
    if doc.type == Type.REVALUE:
        return money(have * (line.unit_cost or 0)) - value
    return money(value * line.quantity / have) if have else ZERO


# Workflow steps -------------------------------------------------------------

def post_step(doc, user, reason):
    post_document(doc, user)


def fill_prices(doc, user, reason):
    """Lines without a cost take the price on the item card, or 0 when there is none."""
    unknown = 0
    for line in doc.lines.filter(unit_cost__isnull=True).select_related("item"):
        price = line.item.purchase_price
        unknown += price is None
        line.unit_cost = price if price is not None else ZERO
        line.save(update_fields=["unit_cost"])
    if unknown:
        return _("%(n)d items have no price on their card, so their cost is 0. They stay on the 'Stock without a price' "
                 "report until a cost correction.") % {"n": unknown}


def post_or_ask(doc, user, reason):
    """Post when every rule is met; otherwise send to the factory manager."""
    check_document(doc)
    needed = approvals_needed(doc)
    if needed:
        move(doc, Status.SUBMITTED, note="\n".join(needed))
        return _("%(doc)s needs approval first: %(why)s") % {"doc": doc.number, "why": " ".join(needed)}
    post_document(doc, user)


def approve_step(doc, user, reason):
    doc.approved_by, doc.approved_at = user, timezone.now()
    post_document(doc, user)


@transaction.atomic
def reverse_document(doc, user, reason):
    """Undo a posted document exactly: same quantities, same values, opposite sign."""
    day = _reversal_date(doc.date)
    number = f"{doc.number}/R"
    moves = StockMove.objects.filter(document=doc.number).select_related("item", "warehouse", "cost_center")
    for m in moves.order_by("item_id", "warehouse_id", "id"):
        balance = _locked_balance(m.item, m.warehouse)
        quantity, value = balance.quantity - m.quantity, balance.value - m.value
        if quantity < 0:
            raise StockError(_("%(doc)s cannot be reversed: %(item)s has already been used. %(have)s is left.") % {
                "doc": doc.number, "item": m.item, "have": fmt(balance.quantity)})
        if value < 0 or (quantity == 0 and value != 0):
            raise StockError(_("%(doc)s cannot be reversed: the average cost of %(item)s has changed since. "
                               "Use a cost correction or a stock count instead.") % {"doc": doc.number, "item": m.item})
        _write(balance, -m.quantity, -m.value, date=day, kind="REV", document=number, cost_center=m.cost_center)
    for use in list(CostObjectMaterial.objects.filter(document=doc.number).select_related("cost_center", "item")):
        CostCenter.objects.select_for_update().get(pk=use.cost_center_id)
        if not use.cost_center.active:
            raise StockError(_("%(cc)s is closed.") % {"cc": use.cost_center})
        have, value = at_cost_object(use.cost_center, use.item)
        left, value_left = have - use.quantity, value - use.value
        if left < 0 or value_left < 0 or (left == 0 and value_left != 0):
            raise StockError(_("%(doc)s cannot be reversed: part of %(item)s was already returned, scrapped or used. "
                               "Reverse those documents first.") % {"doc": doc.number, "item": use.item})
        _to_cost_object(use.cost_center, use.item, -use.quantity, -use.value, use.kind, day, number)
    reverse_event(doc.number, user=user, date=day, memo=f"{number}: {reason}")
    move(doc, Status.REVERSED, note=reason)


def _reversal_date(day):
    """The document's own date while its month is open, otherwise today."""
    from ledger.services import period_for

    if period_for(day).locked:
        day = timezone.localdate()
        ensure_open(day)
    return day


# Counting -------------------------------------------------------------------

def _last_move(item, warehouse):
    return StockMove.objects.filter(item=item, warehouse=warehouse).aggregate(m=Max("id"))["m"] or 0


def prepare_count(doc, user, reason):
    """Fill the sheet, and read the system quantity of every line again."""
    balances = StockBalance.objects.filter(warehouse=doc.warehouse, quantity__gt=0)
    if doc.scope == doc.Scope.TOP:
        balances = balances.order_by("-value", "item__code")[:doc.top_items]
    elif doc.scope == doc.Scope.CHOSEN:
        balances = []
    present = set(doc.lines.values_list("item_id", flat=True))
    CountLine.objects.bulk_create([CountLine(document=doc, item=b.item) for b in balances if b.item_id not in present])
    for line in doc.lines.select_related("item"):
        balance = StockBalance.objects.filter(item=line.item, warehouse=doc.warehouse).first()
        line.book_quantity = balance.quantity if balance else ZERO
        line.last_move = _last_move(line.item, doc.warehouse)
        line.save()
    return _("The count sheet has %(n)d items. Write what you counted, then press Finish the count.") % {
        "n": doc.lines.count()}


def _check_count(doc):
    check_date(doc.date)
    lines = list(doc.lines.select_related("item").order_by("item_id"))
    if not lines:
        raise StockError(_("Add at least one line first."))
    for line in lines:
        if line.book_quantity is None:
            raise StockError(_("Press Prepare the count sheet first."))
        if line.counted is None:
            raise StockError(_("%(item)s has not been counted yet.") % {"item": line.item})
        _locked_balance(line.item, doc.warehouse)
        if _last_move(line.item, doc.warehouse) != line.last_move:
            raise StockError(_("%(item)s moved after the count sheet was prepared. Prepare the sheet again and recount it.")
                             % {"item": line.item})
    return lines


def _difference_value(line, warehouse):
    balance = StockBalance.objects.get(item=line.item, warehouse=warehouse)
    if line.counted == 0:
        return -balance.value
    if balance.quantity:
        return money(balance.value * line.counted / balance.quantity) - balance.value
    return money(line.difference * (line.item.purchase_price or 0))   # found, but not in the books


def count_problems(lines, tolerance):
    problems = []
    for line in lines:
        diff = line.difference
        if diff and (not line.book_quantity or abs(diff) * 100 > tolerance * line.book_quantity):
            problems.append(line.item.code)
    return problems


def finish_count(doc, user, reason):
    lines = _check_count(doc)
    settings = CompanySettings.load()
    for line in lines:
        line.difference_value = _difference_value(line, doc.warehouse)
        line.save()
    doc.difference_value = sum((l.difference_value for l in lines), ZERO)
    problems = count_problems(lines, settings.count_tolerance_percent)
    if problems:
        shown = ", ".join(problems[:20]) + ("…" if len(problems) > 20 else "")
        move(doc, Status.SUBMITTED, note=_("Differences above %(p)s%%: %(codes)s") % {
            "p": fmt(settings.count_tolerance_percent), "codes": shown})
        return _("%(doc)s has differences that need approval.") % {"doc": doc.number}
    _post_count(doc, user, lines)


def gross_difference(doc):
    return sum((abs(v or 0) for v in doc.lines.values_list("difference_value", flat=True)), ZERO)


def approve_count(doc, user, reason):
    # Losses and gains are added up without netting, so a large loss cannot hide behind a gain.
    if gross_difference(doc) > CompanySettings.load().manager_limit \
            and not user.has_perm("inventory.approve_large_stockcount"):
        raise StockError(_("Differences of this size are approved by the owner."))
    doc.approved_by, doc.approved_at = user, timezone.now()
    _post_count(doc, user, _check_count(doc))


def _post_count(doc, user, lines):
    move(doc, Status.POSTED, user, stamp="posted")
    gain = loss = ZERO
    for line in lines:
        if not line.difference:
            continue
        value = _difference_value(line, doc.warehouse)
        _write(_locked_balance(line.item, doc.warehouse), line.difference, value, date=doc.date, kind="CNT",
               document=doc.number)
        gain, loss = gain + max(value, ZERO), loss + max(-value, ZERO)
    key = STOCK_ACCOUNT[doc.warehouse.kind]
    for event_type, value in (("stock.count_gain", gain), ("stock.count_loss", loss)):
        if value:
            publish(BusinessEvent(event_type, doc.date, doc.number, {"value": value}, reference=doc.number,
                                  memo=f"{doc._meta.verbose_name} {doc.number}", options={"stock": key}), user)


# Control: stock value = ledger -------------------------------------------------

def compare_with_ledger():
    """Rows of (mapping key, account, stock value, ledger balance)."""
    from ledger.services import balance
    from posting.models import AccountMapping

    totals = dict.fromkeys(dict.fromkeys(STOCK_ACCOUNT.values()), ZERO)
    for kind, value in StockBalance.objects.values_list("warehouse__kind").annotate(v=Sum("value")):
        totals[STOCK_ACCOUNT[kind]] += value
    # Two movements may be mapped to the same account, so compare per account.
    accounts = {}
    for key, value in totals.items():
        mapping = AccountMapping.objects.select_related("account").filter(key=key).first()
        if mapping:
            account, so_far = accounts.get(mapping.account_id, (mapping.account, ZERO))
            accounts[mapping.account_id] = (account, so_far + value)
    return [(account, value, balance(account)) for account, value in accounts.values()]
