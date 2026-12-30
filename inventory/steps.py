"""Which buttons each store document has, and who may press them."""

from django.utils.translation import gettext_lazy as _

from core import workflow
from core.documents import Status
from core.workflow import Step

from . import services
from .models import (CostCorrection, GoodsReceipt, MaterialIssue, MaterialReturn, OffcutReturn, OpeningStock, ScrapNote,
                     StockCount, StockTransfer)

DRAFT, SUBMITTED, POSTED = (Status.DRAFT,), (Status.SUBMITTED,), (Status.POSTED,)


def reverse_step():
    return Step("reverse", _("Reverse"), POSTED, "inventory.reverse_stock", services.reverse_document,
                needs_reason=True, danger=True)


def send_back(perm):
    return Step("send-back", _("Send back"), SUBMITTED, perm, workflow.send_back, needs_reason=True, danger=True)


def _check_and_submit(doc, user, reason):
    services.check_document(doc)
    workflow.move(doc, Status.SUBMITTED, note="")


# Straight to stock: the storekeeper posts what physically moved.
for model, name in ((MaterialReturn, "materialreturn"), (OffcutReturn, "offcutreturn"), (StockTransfer, "stocktransfer")):
    workflow.register(model, Step("post", _("Post"), DRAFT, f"inventory.post_{name}", services.post_step), reverse_step())

# Two people: the storekeeper writes the quantities, someone who may see costs prices and posts.
for model, name in ((OpeningStock, "openingstock"), (GoodsReceipt, "goodsreceipt")):
    workflow.register(model, Step("post", _("Post"), DRAFT, f"inventory.post_{name}", services.post_step,
                                  other_person=True),
                      Step("fill-prices", _("Fill missing prices from the item cards"), DRAFT, f"inventory.post_{name}",
                           services.fill_prices), reverse_step())

workflow.register(
    MaterialIssue,
    Step("post", _("Post"), DRAFT, "inventory.post_materialissue", services.post_or_ask),
    Step("approve", _("Approve and post"), SUBMITTED, "inventory.approve_materialissue", services.approve_step,
         other_person=True),
    send_back("inventory.approve_materialissue"), reverse_step())

for model, name in ((ScrapNote, "scrapnote"), (CostCorrection, "costcorrection")):
    workflow.register(
        model,
        Step("submit", _("Send for approval"), DRAFT, f"inventory.add_{name}", _check_and_submit),
        Step("approve", _("Approve and post"), SUBMITTED, f"inventory.post_{name}", services.approve_step,
             other_person=True),
        send_back(f"inventory.post_{name}"), reverse_step())

workflow.register(
    StockCount,
    Step("prepare", _("Prepare the count sheet"), DRAFT, "inventory.add_stockcount", services.prepare_count),
    Step("finish", _("Finish the count"), DRAFT, "inventory.post_stockcount", services.finish_count),
    Step("approve", _("Approve the differences"), SUBMITTED, "inventory.approve_stockcount", services.approve_count,
         other_person=True),
    send_back("inventory.approve_stockcount"), reverse_step())
