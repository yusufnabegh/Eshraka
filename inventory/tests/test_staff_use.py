"""Problems found by using the system as each role would, kept from coming back."""

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from core.models import CompanySettings
from inventory.models import StockBalance
from ledger import services as ledger
from ledger.models import Account, JournalEntry, JournalLine
from materials.models import Material

from .test_inventory import Base


class StaffUseTests(Base, TestCase):
    def setUp(self):
        self.prepare()
        CompanySettings.objects.update(allow_manual_entries=True)

    def test_costs_cannot_be_guessed_with_a_filter_in_the_address(self):
        StockBalance.objects.create(item=self.mdf, warehouse=self.raw, quantity=10, value=1000)
        Material.objects.filter(pk=self.mdf.pk).update(purchase_price=Decimal("100"))
        probes = [("inventory_stockbalance", "value__gt"), ("inventory_goodsreceipt", "total_value__gt"),
                  ("inventory_stockcount", "difference_value__gt"), ("materials_material", "purchase_price__gt")]
        for role, allowed in (("storekeeper", False), ("accountant", True)):
            self.client.force_login(self.users[role])
            for screen, lookup in probes:
                with self.subTest(role=role, screen=screen):
                    response = self.client.get(reverse(f"admin:{screen}_changelist"), {lookup: "1"})
                    self.assertEqual(response.status_code, 200 if allowed else 400)

    def test_one_balance_hides_its_value_from_the_storekeeper(self):
        balance = StockBalance.objects.create(item=self.mdf, warehouse=self.raw, quantity=10, value=Decimal("7654.30"))
        url = reverse("admin:inventory_stockbalance_change", args=[balance.pk])
        for role, sees in (("storekeeper", False), ("accountant", True)):
            with self.subTest(role=role):
                self.client.force_login(self.users[role])
                page = self.client.get(url).content.decode().replace(",", "")
                self.assertEqual("7654.3" in page, sees)
                self.assertEqual("765.43" in page, sees)

    def _entry(self):
        accounts = [Account.objects.get(code=code) for code in ("5304", "1120")]
        return ledger.create_draft(date=self.today, memo="Bank fee", user=self.users["accountant"], lines=[
            JournalLine(account=accounts[0], debit=Decimal("5")), JournalLine(account=accounts[1], credit=Decimal("5"))])

    def test_accountant_deletes_drafts_but_never_posted_entries(self):
        self.client.force_login(self.users["accountant"])
        draft, posted = self._entry(), self._entry()
        ledger.post(posted, self.users["owner"])
        self.client.post(reverse("admin:ledger_journalentry_delete", args=[draft.pk]), {"post": "yes"})
        self.assertFalse(JournalEntry.objects.filter(pk=draft.pk).exists())
        response = self.client.post(reverse("admin:ledger_journalentry_delete", args=[posted.pk]), {"post": "yes"})
        self.assertEqual(response.status_code, 403)
        # The list screen's "delete selected" must respect the same rule.
        self.client.post(reverse("admin:ledger_journalentry_changelist"),
                         {"action": "delete_selected", "_selected_action": [posted.pk], "post": "yes"})
        self.assertTrue(JournalEntry.objects.filter(pk=posted.pk).exists())

    def test_new_entries_and_counts_start_filled_in(self):
        self.client.force_login(self.users["accountant"])
        form = self.client.get(reverse("admin:ledger_journalentry_add")).context["adminform"].form
        self.assertEqual(form.get_initial_for_field(form.fields["date"], "date"), self.today)
        self.client.force_login(self.users["storekeeper"])
        form = self.client.get(reverse("admin:inventory_stockcount_add")).context["adminform"].form
        self.assertEqual(form.get_initial_for_field(form.fields["warehouse"], "warehouse"), self.raw.pk)
