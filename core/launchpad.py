"""The launchpad: spaces, pages and tiles.

A space is one area of the company (Purchasing, Inventory), a page is one kind
of work inside it, and a tile opens one screen. Each module registers its own
in <module>/tiles.py:

    register(Space("sales", _("Sales"), "customers", 30, pages=(("lists", _("Lists")),)),
             Tile("sales.customer", "sales", "lists", _("Who we sell to"), "customers"))

A person sees only the tiles their role may open. Reports appear by themselves
on the "Reports" page of their module's space, and a screen that has no tile yet
still appears under its module, so nothing a new module adds can be lost.
"""

import re
from dataclasses import dataclass

from django.apps import apps
from django.contrib import admin
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils.functional import SimpleLazyObject
from django.utils.text import capfirst
from django.utils.translation import gettext_lazy as _

from .documents import Document, Status

MY_WORK = 10     # most tiles in "My work" on the home screen
REPORTS, MORE = "reports", "more"


@dataclass(frozen=True)
class Space:
    key: str            # same as the module's code when the space belongs to one module
    title: object
    icon: str           # a symbol in templates/admin/launchpad_icons.html
    order: int = 50
    pages: tuple = ()   # ((key, title), ...)


@dataclass(frozen=True)
class Tile:
    model: str          # "app.model": opens its list
    space: str
    page: str
    subtitle: object = ""
    icon: str = "list"
    daily: bool = False  # shown under "My work" to people who may create one
    count: bool = False  # shows how many there are (documents show their drafts instead)


_SPACES, _TILES = {}, {}


def register(*items):
    for item in items:
        if isinstance(item, Space):
            _SPACES[item.key] = item
        else:
            _TILES[item.model.lower()] = item


def model_title(model):
    """The list's name without the number that used to order the side menu."""
    return capfirst(re.sub(r"^\d+\.\s*", "", str(model._meta.verbose_name_plural)))


def _all_tiles():
    """Registered tiles in their order, then every other screen under its module."""
    screens = {m._meta.label_lower: m for m in admin.site._registry}
    for label, tile in _TILES.items():
        if label in screens:
            yield screens[label], tile
    for label, model in screens.items():
        if label not in _TILES:
            yield model, Tile(label, model._meta.app_label, MORE)


def _space(key):
    if key in _SPACES:
        return _SPACES[key]
    title = apps.get_app_config(key).verbose_name if apps.is_installed(key) else capfirst(key)
    return Space(key, title, "list", 80)


class Launchpad:
    """What one person may open. Built once per request, without counting anything."""

    def __init__(self, request):
        from features.registry import is_enabled

        from .reports import visible_to

        self.request = request
        self.spaces = []
        found = {}

        def add(space_key, page_key, tile):
            pages = found.setdefault(space_key, {})
            pages.setdefault(page_key, []).append({**tile, "space": space_key, "page": page_key})

        switches = {None: True}
        for model, tile in _all_tiles():
            screen = admin.site._registry[model]
            module = getattr(screen, "module_code", None)
            if module not in switches:
                switches[module] = is_enabled(module)
            if not switches[module]:
                continue
            opts = model._meta
            if not any(request.user.has_perm(f"{opts.app_label}.{action}_{opts.model_name}") for action in ("view", "change")):
                continue
            add(tile.space, tile.page, {
                "id": opts.label_lower, "title": model_title(model), "subtitle": tile.subtitle, "icon": tile.icon,
                "url": reverse(f"admin:{opts.app_label}_{opts.model_name}_changelist"),
                "model": model, "spec": tile})
        for report in visible_to(request.user):
            add(report.module or "core", REPORTS, {
                "id": f"report:{report.key}", "title": report.title, "subtitle": "", "icon": "report",
                "url": reverse("report", args=[report.key])})

        for key, pages in found.items():
            space = _space(key)
            titles = {**dict(space.pages), MORE: _("More"), REPORTS: _("Reports")}
            order = list(titles)
            self.spaces.append({
                "key": key, "title": space.title, "icon": space.icon, "order": space.order,
                "url": reverse("space", args=[key]),
                "pages": [{"key": p, "title": titles.get(p, p), "tiles": pages[p], "url": reverse("space", args=[key, p])}
                          for p in sorted(pages, key=lambda p: order.index(p) if p in order else 99)]})
        self.spaces.sort(key=lambda s: s["order"])

    @property
    def tiles(self):
        return [t for s in self.spaces for p in s["pages"] for t in p["tiles"]]

    @property
    def current(self):
        """The tile of the screen that is open now, if any."""
        if not hasattr(self, "_current"):
            match = self.request.resolver_match
            name, wanted = (match.url_name or "", "") if match else ("", "")
            if name == "report":
                wanted = f"report:{match.kwargs['key']}"
            elif match and match.app_name == "admin":
                wanted = next((m._meta.label_lower for m in admin.site._registry
                               if name.startswith(f"{m._meta.app_label}_{m._meta.model_name}_")), "")
            self._current = next((t for t in self.tiles if t["id"] == wanted), None)
        return self._current

    @property
    def current_space(self):
        match = self.request.resolver_match
        key = self.current["space"] if self.current else match.kwargs.get("space") if match and match.url_name == "space" else None
        return next((s for s in self.spaces if s["key"] == key), None)

    @property
    def current_page(self):
        space = self.current_space
        return space and self.current and next(p for p in space["pages"] if p["key"] == self.current["page"])

    def full(self, tile):
        """The tile with its number and its "New" button, for pages that show it."""
        if "model" not in tile:
            return tile
        model, spec = tile["model"], tile["spec"]
        screen = admin.site._registry[model]
        shown = dict(tile)
        if screen.has_add_permission(self.request):
            opts = model._meta
            shown["add_url"] = reverse(f"admin:{opts.app_label}_{opts.model_name}_add")
        if issubclass(model, Document):
            drafts = screen.get_queryset(self.request).filter(status=Status.DRAFT).count()
            if drafts:
                shown.update(number=drafts, unit=_("Drafts"))
        elif spec.count:
            shown.update(number=screen.get_queryset(self.request).count())
        return shown

    def my_work(self):
        """The documents this person writes; for people who write none, the lists they keep."""
        mine = [t for t in self.tiles if "model" in t and self._writes(t["model"])]
        chosen = [t for t in mine if t["spec"].daily] or mine
        return [self.full(t) for t in chosen[:MY_WORK]]

    def _writes(self, model):
        """By role: some of these are started from another document, so they have no "New" button."""
        return self.request.user.has_perm(f"{model._meta.app_label}.add_{model._meta.model_name}")

    def recent(self, most=6):
        """Screens this person last saved something on, newest first."""
        from django.contrib.admin.models import DELETION, LogEntry

        rows, seen = [], set()
        by_model = {t["model"]: t for t in self.tiles if "model" in t}
        log = LogEntry.objects.filter(user=self.request.user).exclude(action_flag=DELETION).select_related("content_type")
        for entry in log[:40]:
            model = entry.content_type and entry.content_type.model_class()
            key = (entry.content_type_id, entry.object_id)
            if model in by_model and key not in seen and entry.get_admin_url():
                seen.add(key)
                rows.append({"title": entry.object_repr, "subtitle": by_model[model]["title"], "url": entry.get_admin_url(),
                             "icon": by_model[model]["icon"], "at": entry.action_time})
                if len(rows) == most:
                    break
        return rows


def lazy(request):
    return SimpleLazyObject(lambda: Launchpad(request))


def space_view(request, space, page=None):
    from .home import for_user

    pad = Launchpad(request)
    shown = next((s for s in pad.spaces if s["key"] == space), None)
    if shown is None:
        raise Http404
    current = shown["pages"][0] if page is None else next((p for p in shown["pages"] if p["key"] == page), None)
    if current is None:
        raise Http404
    cards, alerts = for_user(request.user, module=space) if current is shown["pages"][0] else ([], [])
    return render(request, "admin/space.html", {
        **admin.site.each_context(request), "title": shown["title"], "space": shown, "page": current,
        "tiles": [pad.full(t) for t in current["tiles"]], "home_cards": cards, "home_alerts": alerts})


def app_view(request, app_label):
    """The admin's own page per app is replaced by the space where its screens are."""
    for tile in Launchpad(request).tiles:
        if "model" in tile and tile["model"]._meta.app_label == app_label:
            return redirect("space", tile["space"])
    return redirect("admin:index")


def urls():
    labels = sorted({m._meta.app_label for m in admin.site._registry})
    view = admin.site.admin_view
    return [
        path("admin/space/<slug:space>/", view(space_view), name="space"),
        path("admin/space/<slug:space>/<slug:page>/", view(space_view), name="space"),
        *(path(f"admin/{label}/", view(app_view), {"app_label": label}) for label in labels),
    ]
