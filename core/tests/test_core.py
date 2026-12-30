from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import AuditLog, CompanySettings, Warehouse
from core.roles import NO_COST_ROLES, ROLES, setup_roles


class SettingsTests(TestCase):
    def test_single_settings_row_with_eshraka_defaults(self):
        s = CompanySettings.load()
        CompanySettings().save()
        self.assertEqual(CompanySettings.objects.count(), 1)
        self.assertEqual(s.currency, "EGP")
        self.assertEqual(s.vat_rate, Decimal("14.00"))
        self.assertEqual(s.fiscal_year_start_month, 1)

    def test_approval_levels(self):
        s = CompanySettings.load()
        self.assertEqual(s.approver_level(Decimal("20000")), "purchasing")
        self.assertEqual(s.approver_level(Decimal("33000")), "manager")
        self.assertEqual(s.approver_level(Decimal("100000.01")), "owner")

    def test_manager_limit_cannot_be_below_purchasing_limit(self):
        s = CompanySettings.load()
        s.manager_limit = Decimal("1000")
        with self.assertRaises(ValidationError):
            s.full_clean()

    def test_settings_cannot_be_deleted(self):
        with self.assertRaises(ValidationError):
            CompanySettings.load().delete()


class RoleTests(TestCase):
    def test_nine_roles_created_and_rerun_is_safe(self):
        setup_roles()
        setup_roles()
        self.assertEqual(Group.objects.count(), 9)
        self.assertEqual(set(Group.objects.values_list("name", flat=True)), set(ROLES))

    def test_no_cost_roles_cannot_see_finance(self):
        setup_roles()
        for key in NO_COST_ROLES:
            codenames = set(Group.objects.get(name=key).permissions.values_list("codename", flat=True))
            self.assertFalse({c for c in codenames if "journal" in c or c == "view_account"}, key)

    def test_only_accountant_posts_entries(self):
        setup_roles()
        posters = [g.name for g in Group.objects.filter(permissions__codename="post_journalentry")]
        self.assertEqual(posters, ["accountant"])


class AuditTests(TestCase):
    def test_changes_are_logged_and_log_is_permanent(self):
        w = Warehouse.objects.create(code="WH-X", name_ar="مخزن", kind=Warehouse.Kind.RAW)
        w.name_ar = "مخزن جديد"
        w.save()
        actions = list(AuditLog.objects.filter(object_id=str(w.pk)).values_list("action", flat=True))
        self.assertEqual(sorted(actions), ["create", "update"])
        entry = AuditLog.objects.first()
        with self.assertRaises(ValidationError):
            entry.save()
        with self.assertRaises(ValidationError):
            entry.delete()


class ScreenTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_eshraka", stdout=None)
        cls.admin = get_user_model().objects.create_superuser("admin", password="x")

    def test_admin_pages_load_in_arabic_with_test_banner(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("admin:index"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'dir="rtl"')
        self.assertContains(response, "core/eshraka-logo-ink.png")
        self.assertContains(response, "core/eshraka-theme.css")
        self.assertContains(response, "eshraka-env-strip is-test")
        self.assertNotContains(response, "PRODUCTION")
        CompanySettings.load()
        CompanySettings.objects.update(allow_manual_entries=True)
        for name in ("core_companysettings_changelist", "ledger_account_changelist",
                     "ledger_journalentry_add", "posting_accountmapping_changelist", "core_auditlog_changelist",
                     "features_moduleswitch_changelist"):
            self.assertEqual(self.client.get(reverse(f"admin:{name}")).status_code, 200, name)

    @override_settings(ESHRAKA_ENV="live")
    def test_live_system_shows_production_strip(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, "eshraka-env-strip is-production")
        self.assertNotContains(response, "eshraka-env-strip is-test")


class TranslationTests(TestCase):
    def test_arabic_labels_and_messages(self):
        from django.utils import translation

        from ledger.models import JournalEntry

        with translation.override("ar"):
            self.assertEqual(str(JournalEntry._meta.verbose_name_plural), "القيود اليومية")
            self.assertEqual(str(CompanySettings._meta.verbose_name), "إعدادات إشراقة")
        with translation.override("en"):
            self.assertEqual(str(JournalEntry._meta.verbose_name_plural), "journal entries")
