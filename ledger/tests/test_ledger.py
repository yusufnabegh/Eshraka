from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import translation

from core.models import CompanySettings
from ledger import services
from ledger.chart import load_chart
from ledger.models import Account, JournalEntry, JournalLine
from ledger.services import LedgerError, Line

D = Decimal


class LedgerTests(TestCase):
    # Messages are checked in English; Arabic is checked in core/tests.
    def setUp(self):
        translation.activate("en")
        self.addCleanup(translation.deactivate)

    @classmethod
    def setUpTestData(cls):
        load_chart()
        CompanySettings.load()
        CompanySettings.objects.update(allow_manual_entries=True)   # off at first; see test_manual_switch.py
        User = get_user_model()
        cls.clerk = User.objects.create_user("clerk", password="x")
        cls.accountant = User.objects.create_user("accountant", password="x")
        cls.bank = Account.objects.get(code="1102")
        cls.capital = Account.objects.get(code="3101")
        cls.rent = Account.objects.get(code="5302")
        cls.assets_group = Account.objects.get(code="1")

    def draft(self, amount_debit="1000", amount_credit="1000", day=date(2026, 12, 1)):
        return services.create_draft(
            date=day, memo="Opening capital", user=self.clerk,
            lines=[Line(self.bank, debit=D(amount_debit)), Line(self.capital, credit=D(amount_credit))],
        )

    def test_balanced_entry_posts(self):
        entry = services.post(self.draft(), self.accountant)
        self.assertTrue(entry.is_posted)
        self.assertEqual(entry.number, f"JE-{entry.pk:06d}")
        self.assertEqual(services.balance(self.bank), D("1000"))
        self.assertEqual(services.balance(self.capital), D("1000"))
        self.assertEqual(services.balance(self.assets_group), D("1000"))

    def test_unbalanced_entry_refused(self):
        entry = self.draft("1000", "900")
        with self.assertRaisesMessage(LedgerError, "does not balance"):
            services.post(entry, self.accountant)

    def test_zero_entry_refused(self):
        with self.assertRaises(LedgerError):
            services.validate_lines([Line(self.bank), Line(self.capital)])

    def test_single_line_refused(self):
        with self.assertRaisesMessage(LedgerError, "at least two lines"):
            services.validate_lines([Line(self.bank, debit=D("5"))])

    def test_group_account_refused(self):
        with self.assertRaisesMessage(LedgerError, "group account"):
            services.validate_lines([Line(self.assets_group, debit=D("5")), Line(self.capital, credit=D("5"))])

    def test_creator_cannot_post_own_manual_entry(self):
        with self.assertRaisesMessage(LedgerError, "Another person must approve"):
            services.post(self.draft(), self.clerk)

    def test_posted_entry_cannot_change_or_be_deleted(self):
        entry = services.post(self.draft(), self.accountant)
        entry.memo = "changed"
        with self.assertRaises(ValidationError):
            entry.save()
        with self.assertRaises(ValidationError):
            JournalEntry.objects.get(pk=entry.pk).delete()
        line = entry.lines.first()
        line.debit = D("1")
        with self.assertRaises(ValidationError):
            line.save()
        with self.assertRaises(ValidationError):
            JournalLine.objects.get(pk=line.pk).delete()

    def test_reversal_cancels_entry_and_only_once(self):
        entry = services.post(self.draft(), self.accountant)
        rev = services.reverse(entry, self.accountant, date=date(2026, 12, 2))
        self.assertEqual(rev.reversal_of, entry)
        self.assertEqual(services.balance(self.bank), D("0"))
        with self.assertRaisesMessage(LedgerError, "already been reversed"):
            services.reverse(entry, self.accountant)
        with self.assertRaises(LedgerError):
            services.reverse(rev, self.accountant)

    def test_locked_month_refuses_posting(self):
        services.lock_period(2026, 11, self.accountant)
        entry = self.draft(day=date(2026, 11, 15))
        with self.assertRaisesMessage(LedgerError, "locked"):
            services.post(entry, self.accountant)

    def test_cannot_lock_month_with_drafts(self):
        self.draft(day=date(2026, 10, 5))
        with self.assertRaisesMessage(LedgerError, "draft"):
            services.lock_period(2026, 10, self.accountant)

    def test_automatic_entry_posted_once_per_event(self):
        lines = [Line(self.rent, debit=D("500")), Line(self.bank, credit=D("500"))]
        first = services.record_automatic(date=date(2026, 12, 3), lines=lines, memo="Rent", source_event="x:1")
        again = services.record_automatic(date=date(2026, 12, 3), lines=lines, memo="Rent", source_event="x:1")
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(JournalEntry.objects.filter(source_event="x:1").count(), 1)

    def test_trial_balance_balances(self):
        services.post(self.draft(), self.accountant)
        services.record_automatic(date=date(2026, 12, 3), memo="Rent", source_event="x:2",
                                  lines=[Line(self.rent, debit=D("250.50")), Line(self.bank, credit=D("250.50"))])
        rows = services.trial_balance()
        self.assertEqual(sum(r[1] for r in rows), sum(r[2] for r in rows))

    def test_chart_has_no_orphans_and_types_match_parents(self):
        for account in Account.objects.exclude(parent=None):
            self.assertTrue(account.parent.is_group, account.code)
            self.assertEqual(account.parent.type, account.type, account.code)
