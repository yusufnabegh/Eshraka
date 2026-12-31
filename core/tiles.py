"""The Settings space, and the shared lists that sit with the stock screens."""

from django.utils.translation import gettext_lazy as _

from .launchpad import Space, Tile, register

register(
    Space("core", _("Settings"), "settings", 90, pages=(("company", _("Company")), ("people", _("People and roles")))),
    Tile("core.companysettings", "core", "company", _("Company data, approval limits and tolerances"), "settings"),
    Tile("core.numberrange", "core", "company", _("How new cards are numbered"), "number"),
    Tile("features.moduleswitch", "core", "company", _("Switch parts of the system on or off"), "switch"),
    Tile("auth.user", "core", "people", _("Who can sign in, and their role"), "people", count=True),
    Tile("auth.group", "core", "people", _("What each role may do"), "role"),
    Tile("core.auditlog", "core", "people", _("Who changed what, and when"), "history"),
    Tile("core.warehouse", "inventory", "lists", _("Stores, factory and showroom"), "warehouse"),
    Tile("core.itemgroup", "inventory", "lists", _("Wood, fabric, hardware and others"), "group"),
    Tile("core.unitofmeasure", "inventory", "lists", _("Metre, sheet, piece and others"), "ruler"),
    Tile("core.costcenter", "inventory", "lists", _("Jobs, projects and departments that carry costs"), "target"),
)
