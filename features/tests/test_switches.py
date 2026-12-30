from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings

from core.models import Warehouse
from features import registry
from features.models import ModuleSwitch


class DemoAdmin(registry.ModuleGatedAdmin, admin.ModelAdmin):
    module_code = "demo"


class ModuleSwitchTests(TestCase):
    def setUp(self):
        self._saved = registry.registered()
        registry.register("demo", "تجربة", "Demo")
        self.addCleanup(self._restore)
        self.admin_user = get_user_model().objects.create_superuser("yusuf", password="x")
        self.request = RequestFactory().get("/admin/")
        self.request.user = self.admin_user
        self.demo_admin = DemoAdmin(Warehouse, admin.site)

    def _restore(self):
        registry._REGISTRY.clear()
        registry._REGISTRY.update(self._saved)

    @override_settings(ESHRAKA_ENV="live")
    def test_new_module_starts_off_in_live_and_is_hidden_even_from_superuser(self):
        self.assertIn("demo", registry.ensure_switches())
        self.assertFalse(registry.is_enabled("demo"))
        self.assertFalse(self.demo_admin.has_module_permission(self.request))
        self.assertFalse(self.demo_admin.has_view_permission(self.request))
        self.assertFalse(self.demo_admin.has_add_permission(self.request))

    @override_settings(ESHRAKA_ENV="test")
    def test_new_module_starts_on_in_test(self):
        registry.ensure_switches()
        self.assertTrue(registry.is_enabled("demo"))
        self.assertTrue(self.demo_admin.has_view_permission(self.request))

    @override_settings(ESHRAKA_ENV="live")
    def test_switching_on_shows_it_and_rerun_never_flips_a_switch(self):
        registry.ensure_switches()
        ModuleSwitch.objects.filter(code="demo").update(enabled=True)
        self.assertEqual(registry.ensure_switches(), [])
        self.assertTrue(registry.is_enabled("demo"))
        self.assertTrue(self.demo_admin.has_change_permission(self.request))

    def test_core_modules_are_always_on(self):
        for code in ("core", "ledger", "posting"):
            self.assertTrue(registry.is_enabled(code))
