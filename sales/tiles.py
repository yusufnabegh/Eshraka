from django.utils.translation import gettext_lazy as _

from core.launchpad import Space, Tile, register

register(
    Space("sales", _("Sales"), "people", 30, pages=(("customers", _("Customers")),)),
    Tile("sales.customer", "sales", "customers", _("Who we sell to"), "people", count=True),
)
