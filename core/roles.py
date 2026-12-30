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

ROLES = {
    "owner": {
        "name": _("Owner / General Manager"),
        "perms": VIEW_SETUP + VIEW_FINANCE + VIEW_MATERIALS + MATERIAL_PRICES + [
            "core.view_companysettings", "core.view_auditlog",
            "features.view_moduleswitch", "features.change_moduleswitch",
        ],
    },
    "accountant": {
        "name": _("Accountant"),
        "perms": VIEW_SETUP + VIEW_FINANCE + EDIT_MATERIALS + MATERIAL_PRICES + [
            "core.view_companysettings",
            "core.add_costcenter", "core.change_costcenter",
            "ledger.add_account", "ledger.change_account",
            "ledger.add_journalentry", "ledger.change_journalentry",
            "ledger.add_journalline", "ledger.change_journalline", "ledger.delete_journalline",
            "ledger.change_fiscalperiod", "ledger.lock_fiscalperiod",
            "ledger.post_journalentry", "ledger.reverse_journalentry",
            "posting.change_accountmapping",
        ],
    },
    "purchasing": {
        "name": _("Purchasing officer"),
        "perms": VIEW_SETUP + EDIT_MATERIALS + MATERIAL_PRICES,
    },
    "storekeeper": {
        "name": _("Storekeeper"),
        "perms": ["core.view_warehouse", "core.view_unitofmeasure", "core.view_itemgroup"] + EDIT_MATERIALS,
    },
    "factory_manager": {
        "name": _("Factory manager"),
        "perms": VIEW_SETUP + VIEW_MATERIALS + MATERIAL_PRICES,
    },
    "workshop_supervisor": {
        "name": _("Workshop supervisor"),
        "perms": ["core.view_warehouse", "core.view_unitofmeasure"] + VIEW_MATERIALS,
    },
    "sales": {
        "name": _("Sales / Showroom"),
        "perms": ["core.view_costcenter", "core.view_warehouse", "core.view_itemgroup"],
    },
    "project_manager": {
        "name": _("Project manager / Designer"),
        "perms": ["core.view_costcenter", "core.view_warehouse", "core.view_itemgroup", "core.view_unitofmeasure"]
        + VIEW_MATERIALS,
    },
    "system_admin": {
        "name": _("System administrator"),
        "perms": VIEW_SETUP + EDIT_SETUP + EDIT_MATERIALS + MATERIAL_PRICES + [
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
