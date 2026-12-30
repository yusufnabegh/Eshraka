from django.db.models import Sum
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from core.document_admin import plain
from core.documents import Status
from core.home import Alert, Card, register

from .models import CostCorrection, GoodsReceipt, MaterialIssue, OffcutReturn, OpeningStock, ScrapNote, StockBalance, StockCount
from .services import compare_with_ledger

VIEW, VALUE = "inventory.view_stockbalance", "inventory.view_stock_value"


def report(key):
    return reverse("report", args=[key])


def stock_value(user):
    total = StockBalance.objects.aggregate(v=Sum("value"))["v"] or 0
    return f"{plain(total)} EGP", report("stock-on-hand")


def below_reorder(user):
    from .reports import reorder_list

    return len(reorder_list()), report("reorder")


def waiting(model, status, exclude_own=True):
    """Documents waiting for this person: their own do not count, someone else must act on those."""
    url = f"admin:inventory_{model._meta.model_name}_changelist"

    def count(user):
        qs = model.objects.filter(status=status)
        if exclude_own:
            qs = qs.exclude(created_by=user)
        return qs.count(), f"{reverse(url)}?status__exact={status}"

    return count


def ledger_difference(user):
    return sum(1 for _a, stock, ledger in compare_with_ledger() if stock != ledger), report("stock-vs-ledger")


def unpriced(user):
    return StockBalance.objects.filter(quantity__gt=0, value=0).count(), report("unpriced-stock")


register(
    Card("stock-value", _("Stock value"), VALUE, "inventory", stock_value),
    Alert("stock-ledger", _("Stock value and accounts do not agree"), VALUE, "inventory", ledger_difference, urgent=True),
    Alert("issue-approval", _("Material issues waiting for your approval"), "inventory.approve_materialissue", "inventory",
          waiting(MaterialIssue, Status.SUBMITTED), urgent=True),
    Alert("scrap-approval", _("Scrap notes waiting for your approval"), "inventory.post_scrapnote", "inventory",
          waiting(ScrapNote, Status.SUBMITTED), urgent=True),
    Alert("count-approval", _("Stock counts waiting for your approval"), "inventory.approve_stockcount", "inventory",
          waiting(StockCount, Status.SUBMITTED), urgent=True),
    Alert("cost-approval", _("Cost corrections waiting for your approval"), "inventory.post_costcorrection", "inventory",
          waiting(CostCorrection, Status.SUBMITTED), urgent=True),
    Alert("receipt-prices", _("Goods receipts waiting for prices"), "inventory.post_goodsreceipt", "inventory",
          waiting(GoodsReceipt, Status.DRAFT)),
    Alert("opening-prices", _("Opening stock waiting for prices"), "inventory.post_openingstock", "inventory",
          waiting(OpeningStock, Status.DRAFT)),
    Alert("offcuts-post", _("Offcut returns to receive in the store"), "inventory.post_offcutreturn", "inventory",
          waiting(OffcutReturn, Status.DRAFT)),
    Alert("reorder", _("Items below reorder level"), VIEW, "inventory", below_reorder),
    Alert("unpriced", _("Items in stock without a price"), VALUE, "inventory", unpriced),
)
