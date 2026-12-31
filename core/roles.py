"""The 9 Eshraka roles and what each one may do.

Each role is a Django group. Permissions are written as
"app_label.action_model" (Django's own codenames). Later phases add the
permissions for their new modules here, in one place.

Rules that protect money, enforced in the code as well as here:
- storekeepers and workshop staff never see cost or price screens;
- nobody approves a manual journal entry they created themselves;
- posted accounting entries are never edited or deleted, only reversed.
"""

from django.contrib.auth.models import Group, Permission
from django.utils.translation import gettext_lazy as _

VIEW_SETUP = [
    "core.view_costcenter", "core.view_warehouse", "core.view_unitofmeasure", "core.view_itemgroup",
]
EDIT_RANGES = ["core.view_numberrange", "core.add_numberrange", "core.change_numberrange"]
EDIT_SETUP = [
    "core.add_costcenter", "core.change_costcenter",
    "core.add_warehouse", "core.change_warehouse",
    "core.add_unitofmeasure", "core.change_unitofmeasure",
    "core.add_itemgroup", "core.change_itemgroup",
]
VIEW_FINANCE = [
    "ledger.view_account", "ledger.view_fiscalperiod", "ledger.view_journalentry", "ledger.view_journalline",
    "posting.view_accountmapping",
]

# Storekeepers check names and units; the price is a separate permission.
VIEW_MATERIALS = ["materials.view_material"]
EDIT_MATERIALS = VIEW_MATERIALS + ["materials.add_material", "materials.change_material"]
MATERIAL_PRICES = ["materials.view_material_price"]

# Inventory. The storekeeper writes and posts what physically moves; people who
# may see costs price receipts and opening stock; the factory manager approves
# issues over the plan and scrap; the accountant approves differences.
STOCK_SCREENS = ["openingstock", "goodsreceipt", "materialissue", "materialreturn", "offcutreturn", "scrapnote",
                 "stocktransfer", "stockcount"]
VIEW_STOCK = ["inventory.view_stockbalance"] + [f"inventory.view_{name}" for name in STOCK_SCREENS]
STOCK_VALUE = ["inventory.view_stock_value", "inventory.view_costcorrection"]


def stock_docs(*names, delete=True):
    actions = ("add", "change", "delete") if delete else ("change",)
    return [f"inventory.{action}_{name}" for name in names for action in actions]


# Purchasing. Request, order, receipt, invoice and payment are done by different people.
VIEW_BUYING = [f"purchasing.view_{name}" for name in (
    "supplier", "purchaserequest", "purchaseorder", "receipt", "supplierinvoice", "supplierpayment", "supplierdeposit")]


def buying_docs(*names):
    return [f"purchasing.{action}_{name}" for name in names for action in ("view", "add", "change", "delete")]


ROLES = {
    "owner": {
        "name": _("Owner / General Manager"),
        "perms": VIEW_SETUP + VIEW_FINANCE + VIEW_MATERIALS + MATERIAL_PRICES + [
            "core.view_companysettings", "core.view_auditlog",
            "features.view_moduleswitch", "features.change_moduleswitch",
        ]
        + VIEW_STOCK
        + STOCK_VALUE
        + ["inventory.approve_stockcount", "inventory.approve_large_stockcount", "inventory.post_costcorrection"]
        + ["core.view_numberrange", "sales.view_customer"]
        + VIEW_BUYING
        + ["purchasing.approve_any_amount", "purchasing.approve_supplierpayment", "purchasing.accept_difference"],
    },
    "accountant": {
        "name": _("Accountant"),
        "perms": VIEW_SETUP + VIEW_FINANCE + EDIT_MATERIALS + MATERIAL_PRICES + [
            "core.view_companysettings",
            "core.add_costcenter", "core.change_costcenter", "core.view_numberrange",
            "sales.view_customer", "sales.change_customer",
            "ledger.add_account", "ledger.change_account",
            "ledger.add_journalentry", "ledger.change_journalentry",
            "ledger.delete_journalentry",   # drafts only: a posted entry can never be deleted
            "ledger.add_journalline", "ledger.change_journalline", "ledger.delete_journalline",
            "ledger.change_fiscalperiod", "ledger.lock_fiscalperiod",
            "ledger.post_journalentry", "ledger.reverse_journalentry",
            "posting.change_accountmapping",
        ]
        + VIEW_STOCK
        + STOCK_VALUE
        + stock_docs("openingstock", "goodsreceipt", "costcorrection")
        + ["inventory.post_openingstock", "inventory.post_goodsreceipt", "inventory.post_costcorrection", "inventory.approve_stockcount", "inventory.reverse_stock"]
        + VIEW_BUYING
        + buying_docs("supplierinvoice", "supplierpayment", "supplierdeposit")
        + ["purchasing.approve_supplier", "purchasing.approve_up_to_second_limit", "purchasing.post_supplierinvoice",
           "purchasing.post_supplierpayment", "purchasing.post_supplierdeposit", "purchasing.reverse_purchasing"],
    },
    "purchasing": {
        "name": _("Purchasing officer"),
        "perms": VIEW_SETUP + EDIT_MATERIALS + MATERIAL_PRICES
        + VIEW_STOCK
        + STOCK_VALUE
        + stock_docs("goodsreceipt", delete=False)
        + ["inventory.post_goodsreceipt"]
        + VIEW_BUYING
        + buying_docs("purchaserequest", "purchaseorder")
        + ["purchasing.add_supplier", "purchasing.change_supplier", "purchasing.approve_up_to_first_limit",
           "purchasing.confirm_purchaseorder", "purchasing.accept_difference"],
    },
    "storekeeper": {
        "name": _("Storekeeper"),
        "perms": ["core.view_warehouse", "core.view_unitofmeasure", "core.view_itemgroup"] + EDIT_MATERIALS
        + ["core.view_costcenter"]
        + VIEW_STOCK
        + stock_docs(*STOCK_SCREENS)
        + ["inventory.post_materialissue", "inventory.post_materialreturn", "inventory.post_offcutreturn", "inventory.post_stocktransfer", "inventory.post_stockcount"]
        + buying_docs("purchaserequest", "receipt")
        + ["purchasing.view_purchaseorder", "purchasing.view_supplier", "purchasing.post_receipt"],
    },
    "factory_manager": {
        "name": _("Factory manager"),
        "perms": VIEW_SETUP + VIEW_MATERIALS + MATERIAL_PRICES
        + VIEW_STOCK
        + STOCK_VALUE
        + ["inventory.approve_materialissue", "inventory.post_scrapnote", "inventory.reverse_stock"]
        + VIEW_BUYING[:4]
        + buying_docs("purchaserequest")
        + ["purchasing.view_supplierinvoice", "purchasing.approve_up_to_second_limit", "purchasing.accept_difference"],
    },
    "workshop_supervisor": {
        "name": _("Workshop supervisor"),
        "perms": ["core.view_warehouse", "core.view_unitofmeasure"] + VIEW_MATERIALS
        + ["core.view_costcenter", "inventory.view_stockbalance", "inventory.view_materialissue", "inventory.view_offcutreturn", "inventory.view_scrapnote"]
        + stock_docs("offcutreturn", "scrapnote"),
    },
    "sales": {
        "name": _("Sales / Showroom"),
        "perms": ["core.view_costcenter", "core.view_warehouse", "core.view_itemgroup", "sales.view_customer",
                  "sales.add_customer", "sales.change_customer"],
    },
    "project_manager": {
        "name": _("Project manager / Designer"),
        "perms": ["core.view_costcenter", "core.view_warehouse", "core.view_itemgroup", "core.view_unitofmeasure"]
        + VIEW_MATERIALS
        + ["sales.view_customer", "inventory.view_stockbalance", "inventory.view_materialissue", "inventory.view_materialreturn"]
        + buying_docs("purchaserequest")
        + ["purchasing.view_purchaseorder"],
    },
    "system_admin": {
        "name": _("System administrator"),
        "perms": VIEW_SETUP + EDIT_SETUP + EDIT_RANGES + EDIT_MATERIALS + MATERIAL_PRICES + [
            "materials.import_material",
            "core.view_companysettings", "core.change_companysettings", "core.view_auditlog",
            "auth.view_user", "auth.add_user", "auth.change_user", "auth.view_group",
            "posting.view_accountmapping", "posting.change_accountmapping",
            "features.view_moduleswitch", "features.change_moduleswitch",
        ],
    },
}

# Roles that must never see costs or prices.
NO_COST_ROLES = {"storekeeper", "workshop_supervisor"}


def group_name(key):
    """Groups are stored under a stable English key so code can find them;
    the translated name is shown to users."""
    return key


def setup_roles():
    """Create or update the 9 groups. Safe to run again at any time."""
    created = []
    for key, spec in ROLES.items():
        group, was_created = Group.objects.get_or_create(name=group_name(key))
        perms = []
        for dotted in spec["perms"]:
            app_label, codename = dotted.split(".", 1)
            try:
                perms.append(Permission.objects.get(content_type__app_label=app_label, codename=codename))
            except Permission.DoesNotExist as exc:
                raise RuntimeError(f"Role '{key}' refers to unknown permission '{dotted}'") from exc
        group.permissions.set(perms)
        if was_created:
            created.append(key)
    return created
