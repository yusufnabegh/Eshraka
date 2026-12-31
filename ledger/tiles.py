from django.utils.translation import gettext_lazy as _

from core.launchpad import Space, Tile, register

register(
    Space("ledger", _("Finance"), "finance", 40, pages=(("books", _("Accounting")), ("setup", _("Accounts setup")))),
    Tile("ledger.journalentry", "ledger", "books", _("Every entry in the accounts"), "journal"),
    Tile("ledger.fiscalperiod", "ledger", "books", _("Open and lock months"), "calendar"),
    Tile("ledger.account", "ledger", "setup", _("All accounts and their groups"), "accounts"),
    Tile("posting.accountmapping", "ledger", "setup", _("Which account each movement uses"), "link"),
)
