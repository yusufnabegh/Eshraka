from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import RequestFactory, TestCase
from django.urls import reverse

from core import launchpad
from core.roles import ROLES
from features.models import ModuleSwitch


class LaunchpadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_eshraka", stdout=None)
        cls.users = {}
        for role in ROLES:
            user = get_user_model().objects.create_user(f"u_{role}", is_staff=True)
            user.groups.add(Group.objects.get(name=role))
            cls.users[role] = user

    def pad(self, role):
        request = RequestFactory().get("/admin/")
        request.user = get_user_model().objects.get(pk=self.users[role].pk)
        request.resolver_match = None
        return launchpad.Launchpad(request)

    def ids(self, role):
        return {t["id"] for t in self.pad(role).tiles}

    def test_every_tile_and_page_opens_for_every_role(self):
        for role, user in self.users.items():
            self.client.force_login(user)
            pad = self.pad(role)
            self.assertTrue(pad.spaces, role)
            urls = [p["url"] for s in pad.spaces for p in s["pages"]] + [s["url"] for s in pad.spaces]
            urls += [t["url"] for t in pad.tiles] + [t["add_url"] for t in map(pad.full, pad.tiles) if "add_url" in t]
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 200, (role, url))

    def test_every_screen_a_role_may_view_has_a_tile(self):
        for role, user in self.users.items():
            request = RequestFactory().get("/admin/")
            request.user = get_user_model().objects.get(pk=user.pk)
            for model, screen in admin.site._registry.items():
                self.assertEqual(model._meta.label_lower in self.ids(role), screen.has_view_or_change_permission(request),
                                 (role, model))

    def test_storekeeper_sees_no_money(self):
        ids = self.ids("storekeeper")
        self.assertNotIn("purchasing.supplierinvoice", ids)
        self.assertNotIn("report:unpriced-stock", ids)
        self.client.force_login(self.users["storekeeper"])
        self.client.cookies["django_language"] = "en"
        for url in (reverse("admin:index"), reverse("space", args=["purchasing"]), reverse("space", args=["inventory"])):
            response = self.client.get(url)
            self.assertNotContains(response, "Stock value")
            self.assertNotContains(response, "Owed to suppliers")
        self.assertEqual(self.client.get(reverse("space", args=["purchasing", "paying"])).status_code, 404)

    def test_a_module_that_is_off_has_no_space(self):
        ModuleSwitch.objects.filter(code="purchasing").update(enabled=False)
        self.assertNotIn("purchasing", [s["key"] for s in self.pad("owner").spaces])
        self.client.force_login(self.users["owner"])
        self.assertEqual(self.client.get(reverse("space", args=["purchasing"])).status_code, 404)

    def test_a_screen_without_a_tile_still_shows_under_its_module(self):
        tile = launchpad._TILES.pop("sales.customer")
        self.addCleanup(launchpad._TILES.__setitem__, "sales.customer", tile)
        space = next(s for s in self.pad("sales").spaces if s["key"] == "sales")
        self.assertEqual([p["key"] for p in space["pages"]], ["more"])

    def test_old_module_page_leads_to_its_space(self):
        self.client.force_login(self.users["storekeeper"])
        self.assertRedirects(self.client.get("/admin/inventory/"), reverse("space", args=["inventory"]))
        self.assertRedirects(self.client.get("/admin/auth/"), reverse("admin:index"))

    def test_home_shows_drafts_and_new_buttons_of_the_role(self):
        from core.models import Warehouse
        from inventory.models import StockTransfer

        StockTransfer.objects.create(created_by=self.users["storekeeper"], warehouse=Warehouse.objects.first(),
                                     to_warehouse=Warehouse.objects.last())
        work = {t["id"]: t for t in self.pad("storekeeper").my_work()}
        self.assertEqual(work["inventory.stocktransfer"]["number"], 1)
        self.assertIn("add_url", work["inventory.stocktransfer"])
        self.assertNotIn("add_url", work["purchasing.receipt"])     # started from the order
        self.assertEqual(self.pad("owner").my_work(), [])
