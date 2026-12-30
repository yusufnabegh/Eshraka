"""Manual entries are off at first; documents and reversals keep working."""

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from core.models import CompanySettings
from inventory.models import MaterialIssue
from inventory.tests.test_inventory import Base, bal
from ledger import services
from ledger.models import Account, JournalEntry

URL = "admin:ledger_journalentry_"


class ManualSwitchTests(Base, TestCase):
    def setUp(self):
        self.prepare()

    def switch(self, on):
        CompanySettings.objects.update(allow_manual_entries=on)

    def draft(self):
        return services.create_draft(date=self.today, user=self.users["accountant"], lines=[
            services.Line(Account.objects.get(code="5304"), debit=Decimal(5)),
            services.Line(Account.objects.get(code="1102"), credit=Decimal(5))])

    def test_off_at_first_and_refused_for_everyone(self):
        self.assertFalse(CompanySettings.load().allow_manual_entries)
        with self.refused("switched off"):
            self.draft()
        for role in ("accountant", "owner"):
            self.client.force_login(self.users[role])
            self.assertEqual(self.client.get(reverse(URL + "add")).status_code, 403)
            self.assertEqual(self.client.post(reverse(URL + "add"), {}).status_code, 403)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_documents_and_their_reversals_still_post(self):
        self.receive(self.mdf, "10", "100")
        doc = self.issue(self.mdf, "4")
        self.assertEqual(bal("1141"), Decimal(400))
        self.do(doc, "reverse", by="accountant", reason="x")
        self.assertEqual(bal("1141"), Decimal(0))
        self.assertEqual(MaterialIssue.objects.get().status, "reversed")
        self.assertAgrees()

    def test_old_draft_can_be_deleted_but_not_edited_or_posted(self):
        self.switch(True)
        draft = self.draft()
        self.switch(False)
        with self.refused("switched off"):
            services.post(draft, self.users["owner"])
        self.client.force_login(self.users["accountant"])
        change = reverse(URL + "change", args=[draft.pk])
        self.assertEqual(self.client.get(change).status_code, 200)
        self.assertEqual(self.client.post(change, {}).status_code, 403)
        self.client.post(reverse(URL + "delete", args=[draft.pk]), {"post": "yes"})
        self.assertFalse(JournalEntry.objects.exists())

    def test_posted_manual_entry_can_be_corrected_after_switching_off(self):
        self.switch(True)
        entry = services.post(self.draft(), self.users["owner"])
        self.switch(False)
        services.reverse(entry, self.users["accountant"])
        self.assertEqual(bal("5304"), Decimal(0))

    def test_switching_on_opens_the_screen(self):
        self.switch(True)
        self.client.force_login(self.users["accountant"])
        self.assertEqual(self.client.get(reverse(URL + "add")).status_code, 200)
