"""Every posting rule must produce a balanced entry, and the real examples
from the Eshraka plan must come out with the right numbers."""

from datetime import date
from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase
from django.utils import translation

from core.models import CostCenter
from ledger import services as ledger
from ledger.models import Account, JournalEntry
from posting.events import BusinessEvent
from posting.models import AccountMapping
from posting.registry import all_rules
from posting.service import PostingError, build_lines, publish

D = Decimal
DAY = date(2026, 12, 1)


def bal(code, **kw):
    return ledger.balance(Account.objects.get(code=code), **kw)


class PostingTests(TestCase):
    # Messages are checked in English; Arabic is checked in core/tests.
    def setUp(self):
        translation.activate("en")
        self.addCleanup(translation.deactivate)

    @classmethod
    def setUpTestData(cls):
        call_command("seed_basics", stdout=None)
        call_command("seed_chart", stdout=None)
        call_command("seed_mappings", stdout=None)
        cls.villa = CostCenter.objects.create(code="PRJ-001", name_ar="فيلا التجمع", kind=CostCenter.Kind.PROJECT)

    def test_every_rule_balances_with_sample_amounts(self):
        sample = {"cost": D("100"), "net": D("100"), "vat": D("14"), "amount": D("100"), "value": D("100"),
                  "certified": D("100"), "retention": D("10"), "chargeback": D("5")}
        self.assertGreaterEqual(len(all_rules()), 20)
        for event_type, spec in all_rules().items():
            event = BusinessEvent(type=event_type, date=DAY, key="sample", amounts=sample)
            lines = build_lines(event)
            debit = sum(D(l.debit) for l in lines)
            credit = sum(D(l.credit) for l in lines)
            self.assertEqual(debit, credit, event_type)
            self.assertGreater(debit, 0, event_type)
            self.assertTrue(spec.description, event_type)

    def test_purchase_example_mdf_boards(self):
        # 30 MDF sheets at 1,100 = 33,000, VAT 14% = 4,620
        publish(BusinessEvent("purchase.goods_received", DAY, "GRN-1", {"cost": D("33000")}))
        publish(BusinessEvent("purchase.supplier_invoice", DAY, "PINV-1", {"net": D("33000"), "vat": D("4620")}))
        self.assertEqual(bal("1140"), D("33000"))   # raw materials
        self.assertEqual(bal("2102"), D("0"))       # nothing left "received not invoiced"
        self.assertEqual(bal("1120"), D("4620"))    # VAT input
        self.assertEqual(bal("2101"), D("37620"))   # owed to supplier

    def test_waste_example_ten_desks(self):
        # Plan example: 13 sheets issued at 1,100; 1.5 sheets returned as offcuts; 10 desks finished.
        publish(BusinessEvent("purchase.goods_received", DAY, "GRN-2", {"cost": D("14300")}))
        publish(BusinessEvent("stock.issued_to_production", DAY, "WO-1/issue", {"cost": D("14300")}))
        publish(BusinessEvent("stock.offcuts_returned", DAY, "WO-1/offcuts", {"value": D("1650")}))
        publish(BusinessEvent("mfg.scrap", DAY, "WO-1/scrap", {"value": D("1650")}))  # 1.5 sheets scrapped
        publish(BusinessEvent("mfg.finished", DAY, "WO-1/done", {"cost": D("11000")}))
        self.assertEqual(bal("1141"), D("0"))      # work in progress fully cleared
        self.assertEqual(bal("1143"), D("1650"))   # offcuts kept with their value
        self.assertEqual(bal("5103"), D("1650"))   # scrap visible as a cost
        self.assertEqual(bal("1142"), D("11000"))  # finished desks

    def test_subcontractor_example_electrician(self):
        # 70 points x 500 = 35,000 certified; 10% retention; 1,200 extra cables charged back.
        entry = publish(BusinessEvent("subcontract.certificate", DAY, "SC-1/cert-1",
                                      {"certified": D("35000"), "retention": D("3500"), "chargeback": D("1200")},
                                      cost_center=self.villa))
        self.assertEqual(bal("2103"), D("30300"))
        self.assertEqual(bal("2104"), D("3500"))
        self.assertEqual(bal("5102", cost_center=self.villa), D("33800"))
        self.assertTrue(all(l.cost_center == self.villa for l in entry.lines.all()))

    def test_showroom_sale_example(self):
        publish(BusinessEvent("sales.invoice", DAY, "SINV-1", {"net": D("18000"), "vat": D("2520")},
                              options={"channel": "showroom"}))
        publish(BusinessEvent("sales.cost_of_goods", DAY, "SINV-1/cogs", {"cost": D("12500")}))
        self.assertEqual(bal("4101") - bal("5101"), D("5500"))  # profit on the desk
        self.assertEqual(bal("2110"), D("2520"))

    def test_same_event_twice_posts_once(self):
        event = BusinessEvent("sales.receipt", DAY, "RCPT-1", {"amount": D("100")})
        self.assertEqual(publish(event).pk, publish(event).pk)
        self.assertEqual(JournalEntry.objects.filter(source_event=event.source_event).count(), 1)

    def test_unknown_event_and_missing_amounts_refused(self):
        with self.assertRaisesMessage(PostingError, "no posting rule"):
            publish(BusinessEvent("nothing.here", DAY, "x", {"cost": D("1")}))
        with self.assertRaisesMessage(PostingError, "missing amounts"):
            publish(BusinessEvent("mfg.finished", DAY, "x", {}))
        with self.assertRaisesMessage(PostingError, "negative"):
            publish(BusinessEvent("mfg.finished", DAY, "x", {"cost": D("-5")}))

    def test_mapping_change_redirects_postings_without_code_change(self):
        AccountMapping.objects.filter(key="revenue_showroom").update(account=Account.objects.get(code="4104"))
        publish(BusinessEvent("sales.invoice", DAY, "SINV-2", {"net": D("1000")}))
        self.assertEqual(bal("4104"), D("1000"))
        self.assertEqual(bal("4101"), D("0"))

    def test_locked_month_blocks_automatic_postings(self):
        ledger.lock_period(2026, 12)
        with self.assertRaisesMessage(ledger.LedgerError, "locked"):
            publish(BusinessEvent("sales.receipt", DAY, "RCPT-2", {"amount": D("100")}))
