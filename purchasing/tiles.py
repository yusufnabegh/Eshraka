from django.utils.translation import gettext_lazy as _

from core.launchpad import Space, Tile, register

register(
    Space("purchasing", _("Purchasing"), "cart", 10, pages=(
        ("buying", _("Buying")), ("paying", _("Invoices and payments")))),
    Tile("purchasing.purchaserequest", "purchasing", "buying", _("Ask for what you need"), "request", daily=True),
    Tile("purchasing.purchaseorder", "purchasing", "buying", _("Order from a supplier"), "cart", daily=True),
    Tile("purchasing.receipt", "purchasing", "buying", _("Receive what was ordered"), "receive", daily=True),
    Tile("purchasing.supplier", "purchasing", "buying", _("Who we buy from"), "truck", count=True),
    Tile("purchasing.supplierinvoice", "purchasing", "paying", _("Match the invoice with the order"), "invoice", daily=True),
    Tile("purchasing.supplierpayment", "purchasing", "paying", _("Pay what is due"), "money", daily=True),
    Tile("purchasing.supplierdeposit", "purchasing", "paying", _("Paid before the goods arrive"), "deposit", daily=True),
)
