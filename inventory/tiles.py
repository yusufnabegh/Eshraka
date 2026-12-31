from django.utils.translation import gettext_lazy as _

from core.launchpad import Space, Tile, register

register(
    Space("inventory", _("Inventory"), "warehouse", 20, pages=(
        ("daily", _("Daily work")), ("control", _("Counts and corrections")), ("lists", _("Items and lists")))),
    Tile("inventory.stockbalance", "inventory", "daily", _("What is in each store now"), "box"),
    Tile("inventory.goodsreceipt", "inventory", "daily", _("Goods that arrive without an order"), "receive", daily=True),
    Tile("inventory.materialissue", "inventory", "daily", _("Give materials to a job"), "issue", daily=True),
    Tile("inventory.materialreturn", "inventory", "daily", _("Unused materials come back"), "return", daily=True),
    Tile("inventory.offcutreturn", "inventory", "daily", _("Useful pieces that are left over"), "offcut", daily=True),
    Tile("inventory.scrapnote", "inventory", "daily", _("Record waste and its reason"), "scrap", daily=True),
    Tile("inventory.stocktransfer", "inventory", "daily", _("Move between stores"), "transfer", daily=True),
    Tile("inventory.stockcount", "inventory", "control", _("Count the store and compare"), "count", daily=True),
    Tile("inventory.costcorrection", "inventory", "control", _("Correct the value of an item"), "correct"),
    Tile("inventory.openingstock", "inventory", "control", _("What was in the store on day one"), "flag"),
)
