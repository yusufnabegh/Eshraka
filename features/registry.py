"""Module switches: a new module stays hidden until it is switched on.

A module that can be switched on and off registers itself in its
AppConfig.ready():

    from features.registry import register
    register("materials", "قائمة الخامات", "Materials list")

and its admin classes inherit ModuleGatedAdmin with module_code set.

When a module is first installed it starts ON in the Test system (so it
can be tried) and OFF in the Live system (so nobody sees it until the
owner or system administrator switches it on).
"""

from dataclasses import dataclass

from django.conf import settings

ALWAYS_ON = frozenset({"core", "ledger", "posting", "features"})


@dataclass(frozen=True)
class OptionalModule:
    code: str
    name_ar: str
    name_en: str


_REGISTRY: dict[str, OptionalModule] = {}


def register(code, name_ar, name_en):
    _REGISTRY[code] = OptionalModule(code, name_ar, name_en)


def registered():
    return dict(_REGISTRY)


def ensure_switches():
    """Create a switch for every registered module that has none yet. Never
    changes a switch that already exists."""
    from .models import ModuleSwitch

    starts_on = settings.ESHRAKA_ENV == "test"
    created = []
    for module in _REGISTRY.values():
        _, made = ModuleSwitch.objects.get_or_create(
            code=module.code,
            defaults={"name_ar": module.name_ar, "name_en": module.name_en, "enabled": starts_on},
        )
        if made:
            created.append(module.code)
    return created


def is_enabled(code):
    if code in ALWAYS_ON:
        return True
    from .models import ModuleSwitch

    return ModuleSwitch.objects.filter(code=code, enabled=True).exists()


class ModuleGatedAdmin:
    """Mix into a ModelAdmin: its screens disappear while the module is off."""

    module_code = None

    def _module_on(self):
        return self.module_code is None or is_enabled(self.module_code)

    def has_module_permission(self, request):
        return self._module_on() and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return self._module_on() and super().has_view_permission(request, obj)

    def has_add_permission(self, request, *args, **kwargs):
        return self._module_on() and super().has_add_permission(request, *args, **kwargs)

    def has_change_permission(self, request, obj=None):
        return self._module_on() and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self._module_on() and super().has_delete_permission(request, obj)
