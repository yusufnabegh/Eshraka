"""The controls of the Purchasing chapter of the plan, with Eshraka's own examples."""

import random
import threading
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from unittest import skipUnless

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.db.models import F
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from core.documents import Status
from core.models import CompanySettings
from core.workflow import WorkflowError
from features.models import ModuleSwitch
from inventory.models import GoodsReceipt, MaterialIssue, StockBalance
from inventory.tests.test_inventory import Base, bal
from ledger.models import JournalEntry
from purchasing import home, reports, services
from purchasing.models import (InvoiceFile, OrderLine, PaymentLine, PurchaseOrder, PurchaseRequest, Receipt, RequestLine, Supplier,
                               SupplierDeposit, SupplierInvoice, SupplierPayment)

D = Decimal
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50


class Buying(Base):
    def prepare(self):
        super().prepare()
        for code in ("inventory", "purchasing"):
            ModuleSwitch.objects.update_or_create(code=code, defaults={"enabled": True})
        self.supplier = Supplier.objects.create(name_ar="أخشاب النيل", approved=True, bank_account="EG-1")
        self.other = Supplier.objects.create(name_ar="مورد آخر", approved=True)

    def request(self, *lines, by="factory_manager", **fields):
        doc = PurchaseRequest.objects.create(created_by=self.users[by], **(fields or {"for_stock": True}))
        for item, quantity in lines:
            RequestLine.objects.create(document=doc, item=item, quantity=D(quantity))
        return doc

    def order(self, *lines, by="purchasing", **fields):
        doc = PurchaseOrder.objects.create(created_by=self.users[by], supplier=self.supplier, warehouse=self.raw, **fields)
        for item, quantity, price in lines:
            OrderLine.objects.create(document=doc, item=item, quantity=D(quantity), unit_price=D(price))
        return doc

    def approved(self, *lines, **fields):
        doc = self.do(self.order(*lines, **fields), "confirm", "purchasing")
        return self.do(doc, "approve", "owner")

    def got(self, order, *quantities):
        self.do(order, "receive", "storekeeper")
        doc = order.go_to
        for line, quantity in zip(doc.lines.all(), quantities):
            line.quantity = D(quantity)
            line.save()
        doc.delivery_note = "DN-1"
        doc.save()
        return self.do(doc)

    def invoice(self, order, number="A-1", price=None, extra=0, vat=None, paper=None, quantity=None):
        self.do(order, "invoice", "accountant")
        doc, net = order.go_to, D(0)
        for line in doc.lines.all():
            line.unit_price = D(price) if price else line.unit_price
            line.quantity = D(quantity) if quantity else line.quantity
            line.save()
            net += line.quantity * line.unit_price
        doc.supplier_number, doc.extra_cost = number, D(extra)
        doc.vat = (net + D(extra)) * D("0.14") if vat is None else D(vat)
        doc.paper_total = net + D(extra) + doc.vat if paper is None else D(paper)
        doc.save()
        return doc

    def pay(self, *pairs, by="accountant", supplier=None, reference="TR-1", **fields):
        doc = SupplierPayment.objects.create(created_by=self.users[by], supplier=supplier or self.supplier, reference=reference, **fields)
        for invoice, amount in pairs:
            PaymentLine.objects.create(document=doc, invoice=invoice, amount=D(amount))
        return doc

    def fails(self, text, doc, step, by, reason="r"):
        with self.assertRaises(WorkflowError) as caught:
            self.do(doc, step, by, reason)
        self.assertIn(text, str(caught.exception))
        doc.refresh_from_db()

    def balanced(self):
        for account, documents, books in services.compare_with_ledger():
            self.assertEqual(documents, books, account)
        stock = sum(b.value for b in StockBalance.objects.filter(warehouse=self.raw))
        self.assertEqual(stock, bal("1140"))


class ChainTests(Buying, TestCase):
    def setUp(self):
        self.prepare()

    def test_request_to_payment(self):
        self.receive(self.mdf, "10", "900")
        request = self.request((self.mdf, "20"))
        self.do(request, "submit", "factory_manager")
        self.assertEqual((request.estimated_total, request.approval_level), (D(18000), "purchasing"))
        self.fails("", request, "approve", "factory_manager")          # own request
        self.fails("", request, "approve", "storekeeper")
        self.do(request, "approve", "purchasing")
        self.do(request, "order", "purchasing")
        order = request.go_to
        order.supplier = self.supplier
        order.save()
        self.do(order, "confirm", "purchasing")
        self.assertEqual(order.status, Status.APPROVED)                # already covered by the request
        request.refresh_from_db()
        self.assertEqual(request.status, Status.CLOSED)
        self.got(order, 12)
        self.assertEqual(bal("2102"), D(12 * 900 + 9000))
        self.got(order, 8)
        order.refresh_from_db()
        self.assertEqual(order.status, Status.CLOSED)
        invoice = self.do(self.invoice(order), "post", "accountant")
        self.assertEqual((invoice.status, invoice.total), (Status.POSTED, D(20520)))
        self.assertEqual(invoice.due_date, self.today + timedelta(days=30))
        self.balanced()
        self.do(invoice, "pay", "accountant")
        payment = invoice.go_to
        payment.reference = "TR-9"
        payment.save()
        self.do(payment, "post", "accountant")
        self.assertEqual(payment.status, Status.SUBMITTED)             # 20,520 is over 20,000
        self.fails("", payment, "approve", "accountant")
        self.do(payment, "approve", "owner")
        invoice.refresh_from_db()
        self.assertEqual((payment.status, invoice.open_amount), (Status.POSTED, 0))
        self.assertEqual(bal("2101"), 0)
        self.balanced()

    def test_request_levels_and_rules(self):
        self.receive(self.mdf, "1", "1000")
        for quantity, level, refused, by in (("20", "purchasing", "storekeeper", "purchasing"),
                                             ("100", "manager", "purchasing", "accountant"),
                                             ("101", "owner", "accountant", "owner")):
            doc = self.do(self.request((self.mdf, quantity)), "submit", "factory_manager")
            self.assertEqual(doc.approval_level, level)
            self.fails("", doc, "approve", refused)
            self.do(doc, "approve", by)
        unknown = self.do(self.request((self.ply, "1")), "submit", "factory_manager")
        self.assertEqual(unknown.approval_level, "manager")
        self.assertIn("BD-2", unknown.approval_note)
        self.fails("Choose the job", self.request((self.mdf, "1"), for_stock=False), "submit", "factory_manager")
        self.fails("not both", self.request((self.mdf, "1"), for_stock=True, cost_center=self.job), "submit", "factory_manager")

    def test_order_needs_approval_unless_covered(self):
        self.receive(self.mdf, "1", "1000")
        order = self.do(self.order((self.mdf, "2", "1000")), "confirm", "purchasing")
        self.assertEqual(order.status, Status.SUBMITTED)               # small, but nobody asked for it
        self.fails("", order, "approve", "purchasing")
        self.do(order, "approve", "factory_manager")
        big = self.do(self.order((self.mdf, "101", "1000")), "confirm", "purchasing")
        self.fails("owner", big, "approve", "factory_manager")
        self.do(big, "send-back", "owner", "too much")
        self.assertEqual(big.status, Status.DRAFT)
        # More than was requested, or dearer than estimated, is not covered either.
        for change in ({"quantity": D(6)}, {"unit_price": D(1060), "price_reason": "x"}):
            request = self.request((self.mdf, "5"))
            self.do(request, "submit", "factory_manager")
            self.do(request, "approve", "purchasing")
            self.do(request, "order", "purchasing")
            order = request.go_to
            order.supplier = self.supplier
            order.save()
            line = order.lines.get()
            for name, value in change.items():
                setattr(line, name, value)
            line.save()
            self.do(order, "confirm", "purchasing")
            self.assertEqual(order.status, Status.SUBMITTED, change)
            self.do(order, "send-back", "owner", "no")
            request.refresh_from_db()
            self.assertEqual(request.status, Status.APPROVED)          # free to order again

    def test_order_rules(self):
        self.receive(self.mdf, "1", "1000")
        self.fails("reason", self.order((self.mdf, "1", "1051")), "confirm", "purchasing")
        self.do(self.order((self.mdf, "1", "1050")), "confirm", "purchasing")
        self.fails("twice", self.order((self.mdf, "1", "1000"), (self.mdf, "1", "1000")), "confirm", "purchasing")
        self.fails("enter the price", self.order((self.mdf, "1", "0")), "confirm", "purchasing")
        self.supplier.bank_account = "EG2"
        self.supplier.save()
        self.assertFalse(self.supplier.approved)
        self.fails("approved supplier", self.order((self.mdf, "1", "1000")), "confirm", "purchasing")

    def test_receipt_rules(self):
        order = self.approved((self.mdf, "100", "10"))
        self.fails("", self.do(self.order((self.ply, "1", "5")), "confirm", "purchasing"), "receive", "storekeeper")
        self.do(order, "receive", "storekeeper")
        receipt = order.go_to
        self.fails("delivery note", receipt, "post", "storekeeper")
        receipt.delivery_note = "1"
        receipt.save()
        self.fails("counted quantity", receipt, "post", "storekeeper")
        receipt.lines.update(quantity=D(0))
        self.fails("Nothing", receipt, "post", "storekeeper")
        receipt.lines.update(quantity=D(106))
        self.fails("more than", receipt, "post", "storekeeper")
        receipt.lines.update(quantity=D(105))
        self.do(receipt)
        order.refresh_from_db()
        self.assertEqual((order.status, self.stock(self.mdf)), (Status.CLOSED, (D(105), D(1050))))
        self.do(receipt, "reverse", "accountant", "wrong")
        order.refresh_from_db()
        self.assertEqual((order.status, self.stock(self.mdf)), (Status.APPROVED, (0, 0)))
        self.do(order, "cancel", "purchasing", "x")
        self.balanced()

    def stock(self, item):
        b = StockBalance.objects.get(item=item, warehouse=self.raw)
        return b.quantity, b.value

    def test_boxes_are_stored_as_pieces(self):
        self.mdf.purchase_unit, self.mdf.purchase_factor = self.mdf.unit, D(100)
        self.mdf.save()
        order = self.approved((self.mdf, "3", "50"))
        self.mdf.purchase_factor = D(200)                              # the order keeps what was agreed
        self.mdf.save()
        self.got(order, 3)
        self.assertEqual(self.stock(self.mdf), (D(300), D(150)))
        self.assertEqual(services.last_price(self.mdf), D(100))

    def test_invoice_arithmetic_and_duplicates(self):
        order = self.approved((self.mdf, "10", "100"))
        self.fails("", order, "invoice", "accountant")                 # nothing received yet
        self.got(order, 6)
        bad = self.invoice(order, paper="999")
        self.fails("add up to", bad, "post", "accountant")
        bad.delete()
        bad = self.invoice(order, vat="200")
        self.fails("VAT is higher", bad, "post", "accountant")
        bad.delete()
        bad = self.invoice(order, quantity="7")
        self.fails("only 6", bad, "post", "accountant")
        bad.delete()
        self.do(self.invoice(order, " A-1 "), "post", "accountant")
        self.got(order, 4)
        again = self.invoice(order, "A-1")
        self.fails("already entered", again, "post", "accountant")
        again.supplier_number = "A-2"
        again.save()
        self.do(again, "post", "accountant")
        self.assertEqual(bal("2102"), 0)
        self.balanced()

    def test_price_difference_needs_another_person_and_follows_the_stock(self):
        order = self.approved((self.mdf, "10", "100"))
        self.got(order, 10)
        self.do(self.doc(MaterialIssue, (self.mdf, "4"), warehouse=self.raw, cost_center=self.job))
        invoice = self.do(self.invoice(order, price="110", extra="50"), "post", "accountant")
        self.assertEqual(invoice.status, Status.SUBMITTED)
        self.fails("", invoice, "accept", "accountant")
        self.do(invoice, "accept", "purchasing", "price went up")
        self.do(invoice, "post-accepted", "accountant")
        # 150 more than booked: 6 of 10 sheets are still here, so 90 to stock and 60 to cost.
        self.assertEqual((self.stock(self.mdf), bal("5106"), bal("2102")), ((D(6), D(690)), D(60), 0))
        self.balanced()
        self.fails("left to pay", self.pay((invoice, "99999")), "post", "accountant")
        self.do(invoice, "reverse", "accountant", "wrong")
        self.assertEqual((self.stock(self.mdf), bal("5106"), bal("2101")), ((D(6), D(600)), 0, 0))
        self.balanced()

    def test_large_difference_needs_a_manager(self):
        order = self.approved((self.mdf, "100", "1000"))
        self.got(order, 100)
        invoice = self.do(self.invoice(order, price="1300"), "post", "accountant")
        self.fails("factory manager", invoice, "accept", "purchasing")
        self.do(invoice, "accept", "factory_manager", "agreed")

    def test_cheaper_invoice(self):
        order = self.approved((self.mdf, "3", "33.3333"), (self.ply, "1", "10"))
        self.got(order, 3, 1)
        invoice = self.do(self.invoice(order, price="9", vat="0", paper="36"), "post", "accountant")
        self.do(invoice, "accept", "purchasing", "discount")
        self.do(invoice, "post-accepted", "accountant")
        self.assertEqual((invoice.total, bal("1140")), (D(36), D(36)))
        self.balanced()

    def paid_order(self, price, number="A-1"):
        order = self.approved((self.mdf, "10", price))
        self.got(order, 10)
        return self.do(self.invoice(order, number), "post", "accountant")

    def test_payment_rules(self):
        invoice = self.paid_order("1000")                              # 11,400 with VAT
        self.fails("transfer or cheque", self.pay((invoice, "1"), reference=""), "post", "accountant")
        self.fails("another supplier", self.pay((invoice, "1"), supplier=self.other), "post", "accountant")
        self.fails("left to pay", self.pay((invoice, "11400"), (invoice, "1")), "post", "accountant")
        self.fails("less than", self.pay((invoice, "10"), withheld=D(10)), "post", "accountant")
        self.fails("", self.pay((invoice, "10")), "post", "purchasing")
        payment = self.do(self.pay((invoice, "1000"), withheld=D(10)), "post", "accountant")
        self.assertEqual((bal("2111"), bal("2101")), (D(10), D(10400)))
        self.fails("Reverse the payment", invoice, "reverse", "accountant")
        self.do(payment, "reverse", "accountant", "bounced")
        invoice.refresh_from_db()
        self.assertEqual((invoice.paid, bal("2111")), (0, 0))
        self.balanced()
        self.supplier.bank_account = "EG-THIEF"
        self.supplier.save()
        self.fails("approved supplier", self.pay((invoice, "10")), "post", "accountant")

    def test_splitting_a_payment_does_not_avoid_approval(self):
        invoice = self.paid_order("3000")
        self.assertEqual(self.do(self.pay((invoice, "15000")), "post", "accountant").status, Status.POSTED)
        second = self.do(self.pay((invoice, "5001")), "post", "accountant")
        self.assertEqual(second.status, Status.SUBMITTED)
        later = self.pay((invoice, "15000"), date=self.today - timedelta(days=7))
        settings = CompanySettings.load()
        self.assertEqual(settings.purchasing_officer_limit, D(20000))
        self.assertEqual(services.recent_payments(self.supplier, later), 0)

    def test_reorder_counts_what_is_coming(self):
        self.mdf.reorder_level = D(50)
        self.mdf.purchase_factor = D(4)
        self.mdf.save()
        self.receive(self.mdf, "10", "5")
        first = self.do(self.request(), "fill-reorder", "factory_manager")
        self.assertEqual(first.lines.get().quantity, D(10))            # 40 sheets = 10 packs of 4
        self.do(first, "submit", "factory_manager")
        second = self.do(self.request(), "fill-reorder", "factory_manager")
        self.assertFalse(second.lines.exists())


class DepositTests(Buying, TestCase):
    def setUp(self):
        self.prepare()

    def deposit(self, order, amount=None, by="accountant", step=True):
        self.do(order, "deposit", by)
        doc = order.go_to
        doc.reference = "TR-D"
        if amount:
            doc.amount = D(amount)
        doc.save()
        return self.do(doc, "post", by) if step else doc

    def test_deposit_to_final_payment(self):
        order = self.approved((self.mdf, "10", "1000"), deposit_percent=D(50))
        deposit = self.deposit(order)
        self.assertEqual((deposit.status, deposit.amount, bal("1130")), (Status.POSTED, D(5700), D(5700)))
        self.assertEqual(services.deposit_room(order), 0)
        self.got(order, 4)
        first = self.do(self.invoice(order), "post", "accountant")         # 4,560: all of it from the deposit
        self.assertEqual((first.deposit_used, first.open_amount, bal("2101"), bal("1130")), (D(4560), 0, 0, D(1140)))
        self.balanced()
        self.got(order, 6)
        second = self.do(self.invoice(order, "A-2"), "post", "accountant")
        self.assertEqual((second.deposit_used, second.open_amount, bal("1130")), (D(1140), D(5700), 0))
        self.fails("already used", deposit, "reverse", "accountant")
        self.balanced()
        self.do(second, "reverse", "accountant", "wrong")
        deposit.refresh_from_db()
        self.assertEqual((deposit.open_amount, bal("1130")), (D(1140), D(1140)))
        self.balanced()
        again = self.do(self.invoice(order, "A-2"), "post", "accountant")
        self.do(self.pay((again, "5700")), "post", "accountant")
        again.refresh_from_db()
        self.assertEqual((again.open_amount, bal("2101")), (0, 0))
        self.fails("Reverse the payment", again, "reverse", "accountant")
        self.assertEqual(reports.statement_rows(None, {"supplier": self.supplier})[-1][-1], 0)
        self.balanced()

    def test_random_steps_always_agree_with_the_ledger(self):
        """People do things in any order. Whatever is refused changes nothing, whatever is accepted agrees."""
        rng, done = random.Random(7), Counter()

        def any_of(model, **where):
            return rng.choice(list(model.objects.filter(**where)) or [None])

        def order():
            lines = [(item, D(rng.randint(1, 900000)) / 10000, D(rng.randint(1, 9000000)) / 10000) for item in (self.mdf, self.ply)]
            doc = self.order(*lines, deposit_percent=rng.choice([0, 30, 100]))
            doc.lines.update(price_reason="x")
            self.do(self.do(doc, "confirm", "purchasing"), "approve", "owner")

        def receive(doc):
            part = rng.choice([D(1), D("0.37")])
            self.got(doc, *[(line.to_receive * part).quantize(D("0.0001")) for line in doc.lines.all() if line.to_receive])

        def invoice(doc):
            self.do(doc, "invoice", "accountant")
            doc, net = doc.go_to, D(0)
            for line in doc.lines.all():
                line.unit_price = (line.unit_price * rng.choice([D(1), D("0.9"), D("1.2")])).quantize(D("0.0001"))
                line.quantity = (line.quantity * rng.choice([D(1), D("0.33")])).quantize(D("0.0001"))
                line.save()
                net += services.money(line.quantity * line.unit_price)
            doc.supplier_number, doc.extra_cost = doc.number, rng.choice([D(0), D("77.77")])
            doc.vat = services.money((net + doc.extra_cost) * D("0.14"))
            doc.paper_total = net + doc.extra_cost + doc.vat
            doc.save()
            if self.do(doc, "post", "accountant").status == Status.SUBMITTED:
                self.do(self.do(doc, "accept", "owner", "x"), "post-accepted", "accountant")

        def pay(doc):
            payment = self.pay((doc, services.money(doc.open_amount * rng.choice([D(1), D("0.4")]))))
            if self.do(payment, "post", "accountant").status == Status.SUBMITTED:
                self.do(payment, "approve", "owner")

        def deposit(doc):
            self.do(doc, "deposit", "accountant")
            SupplierDeposit.objects.filter(pk=doc.go_to.pk).update(reference="x")
            if self.do(doc.go_to, "post", "accountant").status == Status.SUBMITTED:
                self.do(doc.go_to, "approve", "owner")

        def reverse_any():
            doc = any_of(rng.choice([Receipt, SupplierInvoice, SupplierPayment, SupplierDeposit, MaterialIssue]), status="posted")
            self.do(doc, "reverse", "accountant", "x")

        steps = {
            "receive": lambda: receive(any_of(PurchaseOrder, status="approved")),
            "invoice": lambda: invoice(any_of(PurchaseOrder, status__in=["approved", "closed"])),
            "pay": lambda: pay(any_of(SupplierInvoice, status="posted", paid__lt=F("total"))),
            "deposit": lambda: deposit(any_of(PurchaseOrder, status="approved", deposit_percent__gt=0)),
            "return": lambda: self.do(any_of(SupplierDeposit, status="posted"), "return", "accountant", "x"),
            "issue": lambda: self.issue(rng.choice([self.mdf, self.ply]), D(rng.randint(1, 400000)) / 10000),
            "reverse": reverse_any, "order": order,
            "close": lambda: self.do(any_of(PurchaseOrder, status="approved"), "close", "purchasing", "x"),
            "cancel": lambda: self.do(any_of(PurchaseOrder, status="approved"), "cancel", "purchasing", "x"),
        }
        chances = [*steps, "order", "receive", "receive", "invoice", "invoice", "invoice", "pay", "reverse", "reverse", "issue"]
        for _i in range(160):
            name = rng.choice(chances)
            try:
                with transaction.atomic():
                    steps[name]()
                done[name] += 1
            except (WorkflowError, AttributeError) as refused:
                if isinstance(refused, AttributeError) and "NoneType" not in str(refused):
                    raise   # only "there is no such document yet" is expected
            self.balanced()
        self.assertEqual(set(done), set(steps), done)

    def test_deposit_limits(self):
        none = self.approved((self.mdf, "1", "1000"))
        self.fails("", none, "deposit", "accountant")                  # no deposit was agreed
        order = self.approved((self.mdf, "100", "1000"), deposit_percent=D(30))
        self.fails("allows only", self.deposit(order, "34200.01", step=False), "post", "accountant")
        self.fails("", order.deposits.get(), "post", "purchasing")
        order.deposits.all().delete()
        self.assertEqual(self.deposit(order, "15000").status, Status.POSTED)
        second = self.deposit(order, "5001")                           # split, so it still needs the owner
        self.assertEqual(second.status, Status.SUBMITTED)
        self.fails("", second, "approve", "accountant")
        self.fails("Record its return", order, "cancel", "purchasing")
        self.do(second, "approve", "owner")
        self.assertEqual((services.deposit_room(order), bal("1130")), (D(14199), D(20001)))
        self.balanced()

    def test_covered_request_does_not_approve_a_deposit(self):
        self.receive(self.mdf, "1", "1000")
        request = self.request((self.mdf, "5"))
        self.do(request, "submit", "factory_manager")
        self.do(request, "approve", "purchasing")
        self.do(request, "order", "purchasing")
        order = request.go_to
        order.supplier, order.deposit_percent = self.supplier, D(50)
        order.save()
        self.assertEqual(self.do(order, "confirm", "purchasing").status, Status.SUBMITTED)

    def test_supplier_returns_the_deposit(self):
        order = self.approved((self.mdf, "10", "1000"), deposit_percent=D(50))
        deposit, bank = self.deposit(order), bal("1102")
        for _n in range(2):                                            # returned, undone, returned again
            self.do(deposit, "return", "accountant", "no goods")
            self.assertEqual((bal("1130"), bal("1102")), (0, bank + 5700))
            self.fails("Undo the return", deposit, "reverse", "accountant")
            self.balanced()
            self.do(deposit, "undo-return", "accountant", "mistake")
            self.assertEqual((bal("1130"), bal("1102")), (D(5700), bank))
        self.assertEqual(reports.deposit_rows(None, {})[0][-1]["level"], "")
        PurchaseOrder.objects.filter(pk=order.pk).update(status=Status.CLOSED)
        self.assertEqual(reports.deposit_rows(None, {})[0][-1]["level"], "bad")
        self.do(deposit, "reverse", "accountant", "bounced")
        self.assertEqual((bal("1130"), bal("1102")), (0, bank + 5700))
        self.balanced()


class OldReceiptTests(Buying, TestCase):
    """Receipts typed on the store screen before purchasing was switched on."""

    def setUp(self):
        self.prepare()

    def test_draft_becomes_an_order(self):
        grn = self.doc(GoodsReceipt, (self.mdf, "10", "100"), (self.mdf, "5", "130"), (self.ply, "2"),
                       warehouse=self.raw, party="BMIC", paper_number="77")
        self.do(grn, "purchase-order", "purchasing")
        order = grn.go_to
        self.assertEqual((grn.status, order.supplier, order.store_receipt), (Status.CANCELLED, None, None))
        self.assertIn("BMIC", order.notes)
        self.assertEqual([(l.quantity, l.unit_price) for l in order.lines.all()], [(D(15), D(110)), (D(2), None)])
        self.assertFalse(StockBalance.objects.filter(quantity__gt=0).exists())

    def test_posted_receipt_gets_its_invoice(self):
        self.supplier.name_ar = "BMIC"
        Supplier.objects.filter(pk=self.supplier.pk).update(name_ar="BMIC")
        self.mdf.purchase_factor = D(3)
        self.mdf.save()
        grn = self.do(self.doc(GoodsReceipt, (self.mdf, "10", "100"), warehouse=self.raw, party="bmic"), by="accountant")
        self.balanced()
        self.do(grn, "purchase-order", "purchasing")
        order = grn.go_to
        self.assertEqual(order.supplier, self.supplier)
        line = order.lines.get()
        line.quantity = D(4)
        line.save()
        self.fails("must stay as received", order, "confirm", "purchasing")
        line.quantity = D("3.3333")
        line.price_reason = "as received"
        line.save()
        self.do(order, "confirm", "purchasing")
        self.do(order, "approve", "factory_manager")
        self.assertEqual((order.status, bal("1140"), bal("2102")), (Status.CLOSED, D(1000), D(1000)))
        self.balanced()
        invoice = self.do(self.invoice(order, vat="140", paper="1140"), "post", "accountant")
        self.assertEqual((invoice.status, bal("2102"), bal("2101")), (Status.POSTED, 0, D(1140)))
        self.balanced()
        self.fails("already invoiced", grn, "reverse", "accountant")
        self.do(invoice, "reverse", "accountant", "wrong")
        self.do(grn, "reverse", "accountant", "wrong")
        order.refresh_from_db()
        self.assertEqual((order.status, bal("1140"), bal("2102")), (Status.CANCELLED, 0, 0))
        self.balanced()

    def test_nothing_changes_while_purchasing_is_off(self):
        ModuleSwitch.objects.filter(code="purchasing").update(enabled=False)
        grn = self.doc(GoodsReceipt, (self.mdf, "10", "100"), warehouse=self.raw)
        self.fails("Unknown", grn, "purchase-order", "purchasing")
        self.client.force_login(self.users["purchasing"])
        page = self.client.get(reverse("admin:inventory_goodsreceipt_change", args=[grn.pk]))
        self.assertNotContains(page, "purchase-order")
        self.do(self.do(grn, by="accountant"), "reverse", "accountant", "x")
        self.assertEqual(bal("1140"), 0)


class ScreenTests(Buying, TestCase):
    def setUp(self):
        self.prepare()
        self.o = self.approved((self.mdf, "10", "777.77"), deliver_by=self.today - timedelta(days=1))
        self.r = self.got(self.o, 5)
        self.i = self.do(self.invoice(self.o), "post", "accountant")
        self.p = self.do(self.pay((self.i, "100")), "post", "accountant")
        self.o2 = self.approved((self.mdf, "10", "777.77"), deposit_percent=D("33.31"))
        self.do(self.o2, "deposit", "accountant")
        self.d = self.o2.go_to
        self.q = self.do(self.request((self.mdf, "1")), "submit", "factory_manager")

    def test_every_screen_for_every_role_without_leaking_costs(self):
        docs = [self.supplier, self.q, self.o, self.o2, self.r, self.i, self.p, self.d]
        for role, user in self.users.items():
            self.client.force_login(user)
            sees = user.has_perm("inventory.view_stock_value")
            for doc in docs:
                name = doc._meta.model_name
                may = user.has_perm(f"purchasing.view_{name}")
                urls = [reverse(f"admin:purchasing_{name}_changelist"), reverse(f"admin:purchasing_{name}_change", args=[doc.pk])]
                if user.has_perm(f"purchasing.add_{name}") and name not in ("receipt", "supplierinvoice", "supplierdeposit"):
                    urls.append(reverse(f"admin:purchasing_{name}_add"))
                for url in urls:
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200 if may else 403, (role, url))
                    if not sees:
                        for secret in ("777.77", "3,888.85", "7,777.70", "EG-1", "33.31"):
                            self.assertNotIn(secret, response.content.decode(), (role, url))
            self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
            for report in ("open-orders", "price-history", "supplier-ageing", "payment-plan", "supplier-statement",
                           "supplier-performance", "purchasing-vs-ledger", "open-deposits"):
                response = self.client.get(reverse("report", args=[report]), {"supplier": self.supplier.pk})
                allowed = user.has_perm(reports.ORDERS if report == "open-orders" else reports.MONEYS)
                self.assertEqual(response.status_code == 200, allowed, (role, report))
        self.client.force_login(self.users["storekeeper"])
        for query in ("purchaseorder/?net_total__gt=1", "purchaseorder/?deposit_percent__gt=1",
                      "purchaseorder/?deposits__amount__gt=1", "supplier/?bank_account__startswith=EG", "receipt/?total_value__gt=1",
                      "receipt/?order__net_total__gt=1", "receipt/?lines__order_line__unit_price__gt=1",
                      "purchaseorder/?supplier__bank_account=EG-1"):
            self.assertNotEqual(self.client.get("/admin/purchasing/" + query).status_code, 200, query)

    def test_report_numbers(self):
        self.assertEqual(reports.open_rows(None, {})[0][5], D(5))
        self.assertEqual(reports.ageing_rows(None, {})[0][-1], self.i.total - 100)
        self.assertEqual(reports.statement_rows(None, {"supplier": self.supplier})[-1][-1], self.i.total - 100)
        self.assertEqual(reports.performance_rows(None, {})[0][2], 0)
        self.assertEqual(home.requests(self.users["accountant"])[0], 1)
        self.assertEqual(home.requests(self.users["storekeeper"])[0], 0)
        self.assertEqual(home.requests(self.users["factory_manager"])[0], 0)

    def test_order_through_the_browser(self):
        self.client.force_login(self.users["purchasing"])
        url = reverse("admin:purchasing_purchaseorder_add")
        data = {"date": self.today.isoformat(), "supplier": self.supplier.pk, "warehouse": self.raw.pk, "vat_rate": "14", "deposit_percent": "0",
                "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0", "lines-0-item": self.ply.pk, "lines-0-quantity": "2",
                "lines-0-unit_price": "5", "_step-confirm": "1"}
        self.client.post(url, data)
        order = PurchaseOrder.objects.exclude(pk__in=[self.o.pk, self.o2.pk]).get()
        self.assertEqual((order.status, order.net_total, order.created_by), (Status.SUBMITTED, D(10), self.users["purchasing"]))

    def test_invoice_photo(self):
        url = reverse("admin:purchasing_supplierinvoice_addfile", args=[self.i.pk])
        photo = lambda content=PNG: {"photos": SimpleUploadedFile("<b>فاتورة.png", content)}
        self.client.force_login(self.users["purchasing"])
        self.assertEqual(self.client.post(url, photo()).status_code, 403)
        self.client.force_login(self.users["accountant"])
        self.client.post(url, photo(b"<html><script>alert(1)</script>"))
        self.assertEqual(InvoiceFile.objects.count(), 0)
        self.client.post(url, photo())
        file = InvoiceFile.objects.get()
        link = reverse("admin:purchasing_supplierinvoice_file", args=[self.i.pk, file.pk])
        page = self.client.get(reverse("admin:purchasing_supplierinvoice_change", args=[self.i.pk])).content.decode()
        self.assertIn(link, page)
        self.assertNotIn("<b>فاتورة", page)
        response = self.client.get(link)
        self.assertEqual((response.content, response["Content-Type"], response["X-Content-Type-Options"]), (PNG, "image/png", "nosniff"))
        self.client.force_login(self.users["storekeeper"])
        self.assertEqual(self.client.get(link).status_code, 403)

    def test_supplier_is_approved_by_someone_else(self):
        self.client.force_login(self.users["purchasing"])
        self.client.post(reverse("admin:purchasing_supplier_add"), {"name_ar": "جديد", "kind": "local", "payment_days": "15", "active": "on"})
        new = Supplier.objects.get(name_ar="جديد")
        self.assertEqual((new.approved, new.changed_by, new.code[:2]), (False, self.users["purchasing"], "50"))
        approve = {"action": "approve_selected", "_selected_action": [new.pk]}
        changelist = reverse("admin:purchasing_supplier_changelist")
        self.client.post(changelist, approve)
        new.refresh_from_db()
        self.assertFalse(new.approved)
        Supplier.objects.filter(pk=new.pk).update(changed_by=self.users["accountant"])
        self.client.force_login(self.users["accountant"])
        self.client.post(changelist, approve)
        new.refresh_from_db()
        self.assertFalse(new.approved)                                 # own change
        Supplier.objects.filter(pk=new.pk).update(changed_by=self.users["purchasing"])
        self.client.post(changelist, approve)
        new.refresh_from_db()
        self.assertTrue(new.approved)

    def test_switched_off(self):
        self.client.force_login(self.users["accountant"])
        self.assertEqual(self.client.get(reverse("admin:inventory_goodsreceipt_add")).status_code, 403)
        ModuleSwitch.objects.filter(code="purchasing").update(enabled=False)
        self.assertNotEqual(self.client.get(reverse("admin:purchasing_purchaseorder_changelist")).status_code, 200)
        self.assertNotEqual(self.client.get(reverse("report", args=["open-orders"])).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:inventory_goodsreceipt_add")).status_code, 200)


@skipUnless(connection.vendor == "postgresql", "needs row locks")
class TwoPeopleAtOnceTests(Buying, TransactionTestCase):
    def test_same_invoice_paid_and_received_twice(self):
        self.prepare()
        order = self.approved((self.mdf, "10", "100"))
        receipts = []
        for _n in range(2):
            doc = Receipt.objects.create(order=order, created_by=self.users["storekeeper"], delivery_note="1")
            doc.lines.create(order_line=order.lines.get(), quantity=D(10))
            receipts.append(doc)
        self.assertEqual(self.race(receipts, "storekeeper"), 1)
        order.refresh_from_db()
        invoice = self.do(self.invoice(order), "post", "accountant")
        self.assertEqual(self.race([self.pay((invoice, "1140")), self.pay((invoice, "1140"))], "accountant"), 1)
        self.balanced()
        self.assertEqual(JournalEntry.objects.filter(source_event__contains=":PAY-").count(), 1)

    def test_two_deposits_cannot_pass_what_was_agreed(self):
        self.prepare()
        order = self.approved((self.mdf, "10", "100"), deposit_percent=D(50))
        docs = [SupplierDeposit.objects.create(order=order, amount=D(570), reference="1", created_by=self.users["accountant"])
                for _n in range(2)]
        self.assertEqual(self.race(docs, "accountant"), 1)
        self.balanced()

    def race(self, docs, by):
        won, gate = [], threading.Barrier(2)

        def run(doc):
            try:
                gate.wait()
                self.do(type(doc).objects.get(pk=doc.pk), "post", by)
                won.append(doc)
            except WorkflowError:
                pass
            finally:
                connection.close()

        threads = [threading.Thread(target=run, args=(d,)) for d in docs]
        [t.start() for t in threads]
        [t.join() for t in threads]
        return len(won)
