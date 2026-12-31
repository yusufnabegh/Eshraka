from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.models import CostCenter, Warehouse
from core.reports import DAY, MONEY, QTY, Col, Report, choose, from_date, register, text, to_date
from materials.models import Material

from .models import CostObjectMaterial, ScrapReason, StockBalance, StockLine, StockMove
from .services import compare_with_ledger

GROUP = _("Inventory")
VIEW, VALUE = "inventory.view_stockbalance", "inventory.view_stock_value"
ZERO = Decimal(0)


def warehouses():
    return Warehouse.objects.filter(active=True)


def _matching(qs, words, prefix="item__"):
    if words:
        qs = qs.filter(Q(**{f"{prefix}code__icontains": words}) | Q(**{f"{prefix}old_code__iexact": words}) | Q(**{f"{prefix}name_ar__icontains": words})
                       | Q(**{f"{prefix}name_en__icontains": words}))
    return qs


def stock_columns(request):
    columns = [Col(_("item")), Col(_("warehouse")), Col(_("unit")), Col(_("quantity"), QTY)]
    if request.user.has_perm(VALUE):
        columns += [Col(_("average cost"), MONEY), Col(_("value"), MONEY, total=True)]
    return columns


def stock_rows(request, f):
    qs = _matching(StockBalance.objects.filter(quantity__gt=0).select_related("item__unit", "warehouse"), f.get("item"))
    if f.get("warehouse"):
        qs = qs.filter(warehouse=f["warehouse"])
    prices = request.user.has_perm(VALUE)
    return [(b.item, b.warehouse, b.item.unit or "", b.quantity) + ((b.average_cost, b.value) if prices else ())
            for b in qs]


def card_columns(request):
    columns = [Col(_("date"), DAY), Col(_("document")), Col(_("item")), Col(_("warehouse")),
               Col(_("job order, project or cost centre")), Col(_("quantity"), QTY), Col(_("balance after"), QTY)]
    return columns + ([Col(_("value"), MONEY)] if request.user.has_perm(VALUE) else [])


def card_rows(request, f):
    qs = _matching(StockMove.objects.select_related("item", "warehouse", "cost_center"), f.get("item"))
    if f.get("warehouse"):
        qs = qs.filter(warehouse=f["warehouse"])
    if f.get("start"):
        qs = qs.filter(date__gte=f["start"])
    if f.get("end"):
        qs = qs.filter(date__lte=f["end"])
    prices = request.user.has_perm(VALUE)
    return [(m.date, m.document, m.item, m.warehouse, m.cost_center or "", m.quantity, m.balance_quantity)
            + ((m.value,) if prices else ()) for m in qs.order_by("-id")[:5000]]


def reorder_list():
    """(item, on hand, level) for materials below their reorder level."""
    stock = dict(StockBalance.objects.filter(warehouse__kind=Warehouse.Kind.RAW).values_list("item")
                 .annotate(q=Sum("quantity")))
    items = Material.objects.filter(active=True, reorder_level__gt=0).select_related("unit").order_by("code")
    return [(i, stock.get(i.pk, ZERO), i.reorder_level) for i in items if stock.get(i.pk, ZERO) < i.reorder_level]


def consumption_rows(request, f):
    qs = CostObjectMaterial.objects.filter(kind__in=["issued", "returned", "offcut", "scrap"])
    if f.get("start"):
        qs = qs.filter(date__gte=f["start"])
    if f.get("end"):
        qs = qs.filter(date__lte=f["end"])
    if f.get("cost_center"):
        qs = qs.filter(Q(cost_center=f["cost_center"]) | Q(cost_center__parent=f["cost_center"]))
    table = {}
    for r in qs.values("cost_center", "item", "kind").annotate(q=Sum("quantity"), v=Sum("value")):
        table.setdefault((r["cost_center"], r["item"]), {})[r["kind"]] = (r["q"], r["v"])
    centres = CostCenter.objects.in_bulk({k[0] for k in table})
    items = Material.objects.select_related("unit").in_bulk({k[1] for k in table})
    prices = request.user.has_perm(VALUE)
    rows = []
    for (centre, item), kinds in table.items():
        def q(kind):
            return kinds.get(kind, (ZERO, ZERO))[0]

        net = sum((v for _q, v in kinds.values()), ZERO) - kinds.get("scrap", (ZERO, ZERO))[1]
        rows.append((centres[centre], items[item], items[item].unit or "", q("issued"), -q("returned"), -q("offcut"),
                     -q("scrap")) + ((net,) if prices else ()))
    return sorted(rows, key=lambda r: (str(r[0]), str(r[1])))


def consumption_columns(request):
    columns = [Col(_("job order, project or cost centre")), Col(_("item")), Col(_("unit")), Col(_("issued"), QTY),
               Col(_("returned"), QTY), Col(_("offcuts"), QTY), Col(_("scrap"), QTY)]
    return columns + ([Col(_("net cost, scrap included"), MONEY, total=True)] if request.user.has_perm(VALUE) else [])


def scrap_rows(request, f):
    qs = StockLine.objects.filter(document__type="SCR", document__status="posted")
    if f.get("start"):
        qs = qs.filter(document__date__gte=f["start"])
    if f.get("end"):
        qs = qs.filter(document__date__lte=f["end"])
    reasons = dict(ScrapReason.choices)
    grouped = qs.values("scrap_reason", "item").annotate(q=Sum("quantity"), v=Sum("value")).order_by("scrap_reason", "-v")
    items = Material.objects.in_bulk({r["item"] for r in grouped})
    return [(reasons.get(r["scrap_reason"], ""), items[r["item"]], r["q"], r["v"]) for r in grouped]


def idle_rows(request, f):
    """Stock with no issue since the chosen date: money sitting on the shelf."""
    since = f.get("since") or date(2000, 1, 1)
    # A reversed issue did not really move anything, so quantities are netted per item.
    moved = set(StockMove.objects.filter(date__gte=since).filter(Q(kind="ISS") | Q(kind="REV", document__startswith="ISS"))
                .values("item").annotate(q=Sum("quantity")).filter(q__lt=0).values_list("item", flat=True))
    qs = StockBalance.objects.filter(quantity__gt=0).exclude(item__in=moved).select_related("item__unit", "warehouse")
    return [(b.item, b.warehouse, b.item.unit or "", b.quantity, b.value) for b in qs.order_by("-value")]


def ledger_rows(request, f):
    rows = []
    for account, stock, ledger in compare_with_ledger():
        rows.append((account, stock, ledger, stock - ledger, {"level": "bad" if stock != ledger else "good"}))
    return rows


def ninety_days_ago():
    return timezone.localdate() - timedelta(days=90)


register(
    Report("stock-on-hand", _("Stock on hand"), GROUP, VIEW, "inventory", stock_columns, stock_rows,
           {"item": text(_("item")), "warehouse": choose(_("warehouse"), warehouses)}),
    Report("stock-card", _("Stock card: every movement"), GROUP, VIEW, "inventory", card_columns, card_rows,
           {"item": text(_("item")), "warehouse": choose(_("warehouse"), warehouses), "start": from_date(), "end": to_date()},
           help=_("Shows the latest 5,000 movements.")),
    Report("reorder", _("Items below reorder level"), GROUP, VIEW, "inventory",
           [Col(_("item")), Col(_("unit")), Col(_("on hand"), QTY), Col(_("reorder level"), QTY), Col(_("shortage"), QTY)],
           lambda request, f: [(i, i.unit or "", have, level, level - have) for i, have, level in reorder_list()]),
    Report("material-by-job", _("Material used by job, project and cost centre"), GROUP, VIEW, "inventory",
           consumption_columns, consumption_rows,
           {"start": from_date(), "end": to_date(),
            "cost_center": choose(_("job order, project or cost centre"), lambda: CostCenter.objects.all())}),
    Report("scrap", _("Scrap by reason"), GROUP, VALUE, "inventory",
           [Col(_("scrap reason")), Col(_("item")), Col(_("quantity"), QTY), Col(_("value"), MONEY, total=True)],
           scrap_rows, {"start": from_date(), "end": to_date()}),
    Report("idle-stock", _("Stock that is not moving"), GROUP, VALUE, "inventory",
           [Col(_("item")), Col(_("warehouse")), Col(_("unit")), Col(_("quantity"), QTY), Col(_("value"), MONEY, total=True)],
           idle_rows, {"since": from_date(_("No issue since"), ninety_days_ago)}),
    Report("unpriced-stock", _("Stock without a price"), GROUP, VALUE, "inventory",
           [Col(_("item")), Col(_("warehouse")), Col(_("quantity"), QTY)],
           lambda request, f: [(b.item, b.warehouse, b.quantity) for b in StockBalance.objects.filter(
               quantity__gt=0, value=0).select_related("item", "warehouse")],
           help=_("Material issued from these items costs nothing until a cost correction gives them a price.")),
    Report("stock-vs-ledger", _("Stock value compared with the accounts"), GROUP, VALUE, "inventory",
           [Col(_("account")), Col(_("stock value"), MONEY, total=True), Col(_("account balance"), MONEY, total=True),
            Col(_("difference"), MONEY, total=True)], ledger_rows,
           help=_("The difference must always be zero.")),
)
