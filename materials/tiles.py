from django.utils.translation import gettext_lazy as _

from core.launchpad import Tile, register

register(Tile("materials.material", "inventory", "lists", _("Every material and product"), "box", count=True))
