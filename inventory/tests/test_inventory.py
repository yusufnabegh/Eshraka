"""The controls of the Inventory chapter of the plan, with Eshraka's own examples."""

import random
import threading
from datetime import timedelta
from decimal import Decimal
from io import BytesIO, StringIO
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation
from openpyxl import Workbook, load_workbook

from core import workflow
from core.models import AuditLog, CompanySettings, CostCenter, ItemGroup, UnitOfMeasure, Warehouse
from features.models import ModuleSwitch
from inventory import hooks, services, sheets
from inventory.models import (CostCorrection, CostObjectMaterial, GoodsReceipt, MaterialIssue, MaterialReturn, OffcutReturn,
                              OpeningStock, ScrapNote, StockBalance, StockCount, StockLine, StockMove, StockTransfer)
from ledger import services as ledger
from ledger.models import Account, JournalEntry
from materials.models import Material

D = Decimal


def bal(code, **kw):
    return ledger.balance(Account.objects.get(code=code), **kw)


class Base:
    def prepare(self):
        call_command("setup_eshraka", stdout=StringIO())
        translation.activate("en")
        self.addCleanup(translation.deactivate)
        self.today = timezone.localdate()
        self.raw = Warehouse.objects.get(code="WH-RAW")
        self.offcuts = Warehouse.objects.get(code="WH-SCRAP")
        self.finished = Warehouse.objects.get(code="WH-FG")
        self.showroom = Warehouse.objects.get(code="WH-SHOW")
        self.job = CostCenter.objects.create(code="JOB-1", name_ar="أمر شغل", kind="job")
        self.villa = CostCenter.objects.create(code="PRJ-1", name_ar="فيلا", kind="project")
        self.factory = CostCenter.objects.get(code="CC-FACT")
        group, sheet = ItemGroup.objects.get(code="BOARDS"), UnitOfMeasure.objects.get(code="SHEET")
        self.mdf = Material.objects.create(code="BD-1", name_ar="MDF 18", group=group, unit=sheet)
        self.ply = Material.objects.create(code="BD-2", name_ar="كونتر", group=group, unit=sheet)
        self.users = {}
        for role in ("owner", "accountant", "purchasing", "storekeeper", "factory_manager", "workshop_supervisor",
                     "sales", "project_manager"):
            user = get_user_model().objects.create_user(role, password="x", is_staff=True)
            user.groups.add(Group.objects.get(name=role))
            self.users[role] = get_user_model().objects.get(pk=user.pk)

    def doc(self, model, *lines, by="storekeeper", **fields):
        doc = model.objects.create(created_by=self.users[by], **{"date": self.today, **fields})
        for line in lines:
            item, quantity, *rest = line
            extra = rest[0] if rest and isinstance(rest[0], dict) else ({"unit_cost": D(rest[0])} if rest else {})
            StockLine.objects.create(document=doc, item=item, quantity=D(quantity), **extra)
        return doc

    def do(self, doc, step="post", by="storekeeper", reason=""):
        workflow.perform(doc, step, self.users[by], reason)
        return doc

    def receive(self, item, quantity, cost, warehouse=None):
        return self.do(self.doc(GoodsReceipt, (item, quantity, cost), warehouse=warehouse or self.raw), by="accountant")

    def issue(self, item, quantity, to=None, warehouse=None):
        return self.do(self.doc(MaterialIssue, (item, quantity), warehouse=warehouse or self.raw, cost_center=to or self.job))

    def stock(self, item, warehouse=None):
        b = StockBalance.objects.filter(item=item, warehouse=warehouse or self.raw).first()
        return (b.quantity, b.value) if b else (D(0), D(0))

    def assertAgrees(self):
        for account, stock, books in services.compare_with_ledger():
            self.assertEqual(stock, books, account.code)

    def refused(self, text):
        return self.assertRaisesMessage(ValidationError, text)


class StockTests(Base, TestCase):
    def setUp(self):
        self.prepare()

    def test_plan_example_ten_desks_material(self):
        # 13 sheets at 1,100 issued; 1.5 sheets come back as offcuts; 1 sheet scrapped.
        self.receive(self.mdf, "20", "1100")
        self.issue(self.mdf, "13")
        self.assertEqual(bal("1141"), D("14300"))
        self.do(self.doc(OffcutReturn, (self.mdf, "1.5", {"piece_size": "120 x 60", "grade": "A"}),
                         by="workshop_supervisor", warehouse=self.offcuts, cost_center=self.job))
        scrap = self.doc(ScrapNote, (self.mdf, "1", {"scrap_reason": "cutting"}), by="workshop_supervisor",
                         cost_center=self.job)
        self.do(scrap, "submit", by="workshop_supervisor")
        self.do(scrap, "approve", by="factory_manager")
        self.assertEqual(self.stock(self.mdf), (D("7"), D("7700")))
        self.assertEqual(self.stock(self.mdf, self.offcuts), (D("1.5"), D("1650")))
        self.assertEqual(bal("1143"), D("1650"))
        self.assertEqual(bal("5103"), D("1100"))
        self.assertEqual(bal("1141", cost_center=self.job), D("11550"))   # 10.5 sheets left in the job
        self.assertEqual(services.at_cost_object(self.job, self.mdf), (D("10.5"), D("11550")))
        self.assertAgrees()

    def test_moving_average_cost(self):
        self.receive(self.mdf, "10", "1000")
        self.receive(self.mdf, "10", "1200")
        self.assertEqual(self.issue(self.mdf, "5").total_value, D("5500"))
        self.assertEqual(self.stock(self.mdf), (D("15"), D("16500")))
        self.assertAgrees()

    def test_rounding_never_leaves_value_without_stock(self):
        self.receive(self.mdf, "3", "33.3333")   # 100.00
        for _i in range(3):
            self.issue(self.mdf, "1")
        self.assertEqual(self.stock(self.mdf), (D("0"), D("0")))
        self.assertAgrees()

    def test_no_negative_stock_and_nothing_is_saved_when_refused(self):
        self.receive(self.mdf, "5", "100")
        self.receive(self.ply, "5", "100")
        entries = JournalEntry.objects.count()
        doc = self.doc(MaterialIssue, (self.ply, "2"), (self.mdf, "6"), warehouse=self.raw, cost_center=self.job)
        with self.refused("Not enough stock"):
            self.do(doc)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "draft")
        self.assertEqual(self.stock(self.ply)[0], D("5"))
        self.assertEqual(JournalEntry.objects.count(), entries)

    def test_database_itself_refuses_negative_stock(self):
        self.receive(self.mdf, "5", "100")
        with self.assertRaises(IntegrityError), transaction.atomic():
            StockBalance.objects.filter(item=self.mdf).update(quantity=-1)

    def test_no_issue_without_cost_object_or_to_a_closed_one(self):
        self.receive(self.mdf, "5", "100")
        with self.refused("Choose the job order"):
            self.do(self.doc(MaterialIssue, (self.mdf, "1"), warehouse=self.raw))
        self.job.active = False
        self.job.save()
        with self.refused("is closed"):
            self.issue(self.mdf, "1")

    def test_cost_lands_in_the_right_account(self):
        self.receive(self.mdf, "10", "100")
        self.issue(self.mdf, "1", self.job)
        self.issue(self.mdf, "2", self.villa)
        self.issue(self.mdf, "3", self.factory)
        self.issue(self.mdf, "1", CostCenter.objects.get(code="CC-ADMIN"))
        self.assertEqual((bal("1141"), bal("5102", cost_center=self.villa), bal("5205"), bal("5305")),
                         (D("100"), D("200"), D("300"), D("100")))
        self.assertAgrees()

    def test_return_uses_issue_cost_and_cannot_exceed_what_was_issued(self):
        self.receive(self.mdf, "10", "100")
        self.issue(self.mdf, "4", self.villa)
        self.receive(self.mdf, "6", "200")
        self.do(self.doc(MaterialReturn, (self.mdf, "1"), warehouse=self.raw, cost_center=self.villa))
        self.assertEqual(bal("5102"), D("300"))
        with self.refused("only 3"):
            self.do(self.doc(MaterialReturn, (self.mdf, "4"), warehouse=self.raw, cost_center=self.villa))
        self.assertAgrees()

    def test_offcut_and_scrap_rules(self):
        self.receive(self.mdf, "10", "100")
        self.issue(self.mdf, "4")
        with self.refused("piece size"):
            self.do(self.doc(OffcutReturn, (self.mdf, "1"), warehouse=self.offcuts, cost_center=self.job))
        with self.refused("offcuts warehouse"):
            self.do(self.doc(OffcutReturn, (self.mdf, "1", {"piece_size": "1"}), warehouse=self.raw, cost_center=self.job))
        with self.refused("scrap reason"):
            self.do(self.doc(ScrapNote, (self.mdf, "1"), cost_center=self.job), "submit")
        with self.refused("for job orders"):
            self.do(self.doc(ScrapNote, (self.mdf, "1", {"scrap_reason": "defect"}), cost_center=self.villa), "submit")

    def test_transfers(self):
        self.receive(self.mdf, "10", "100")
        with self.refused("reason"):
            self.do(self.doc(StockTransfer, (self.mdf, "1"), warehouse=self.raw, to_warehouse=self.offcuts))
        self.do(self.doc(StockTransfer, (self.mdf, "4"), warehouse=self.raw, to_warehouse=self.offcuts, reason="x"))
        self.assertEqual((bal("1140"), bal("1143")), (D("600"), D("400")))
        self.receive(self.ply, "2", "50", self.finished)
        entries = JournalEntry.objects.count()
        self.do(self.doc(StockTransfer, (self.ply, "2"), warehouse=self.finished, to_warehouse=self.showroom, reason="x"))
        self.assertEqual(JournalEntry.objects.count(), entries)   # same account: no entry needed
        self.assertAgrees()

    def test_work_in_progress_warehouse_holds_no_stock(self):
        with self.refused("does not hold stock"):
            services.stock_in(self.mdf, Warehouse.objects.get(code="WH-WIP"), D(1), D(1), date=self.today, kind="x",
                              document="x")

    def test_receipt_needs_two_people_and_a_price(self):
        doc = self.doc(GoodsReceipt, (self.mdf, "5"), warehouse=self.raw)
        with self.refused("permission"):
            self.do(doc)   # the storekeeper cannot price and post
        with self.refused("cost per unit"):
            self.do(doc, by="accountant")
        own = self.doc(GoodsReceipt, (self.mdf, "5", "1"), by="accountant", warehouse=self.raw)
        with self.refused("another person"):
            self.do(own, by="accountant")

    def test_opening_stock_without_price_then_corrected(self):
        self.mdf.purchase_price = D("1100")
        self.mdf.save()
        doc = self.doc(OpeningStock, (self.mdf, "2"), (self.ply, "3"), warehouse=self.raw)
        self.do(doc, "fill-prices", by="accountant")
        self.do(doc, by="accountant")
        self.assertEqual((bal("1140"), bal("3103")), (D("2200"), D("2200")))
        fix = self.doc(CostCorrection, (self.ply, "0", "500"), by="accountant", warehouse=self.raw, reason="invoice found",
                       is_opening_price=True)
        self.do(fix, "submit", by="accountant")
        with self.refused("another person"):
            self.do(fix, "approve", by="accountant")
        self.do(fix, "approve", by="owner")
        self.assertEqual(self.stock(self.ply), (D("3"), D("1500")))
        self.assertEqual((bal("3103"), bal("5105")), (D("3700"), D("0")))
        down = self.doc(CostCorrection, (self.ply, "0", "400"), by="accountant", warehouse=self.raw, reason="x")
        self.do(down, "submit", by="accountant")
        self.do(down, "approve", by="owner")
        self.assertEqual(bal("5105"), D("300"))
        self.assertAgrees()

    def test_dates(self):
        self.receive(self.mdf, "5", "100")
        with self.refused("future"):
            self.do(self.doc(MaterialIssue, (self.mdf, "1"), warehouse=self.raw, cost_center=self.job,
                             date=self.today + timedelta(days=1)))
        ledger.lock_period(self.today.year, self.today.month)
        with self.refused("locked"):
            self.issue(self.mdf, "1")

    def test_locked_month_blocks_even_stock_without_value(self):
        self.receive(self.mdf, "5", "0")
        self.assertEqual(JournalEntry.objects.count(), 0)
        ledger.lock_period(self.today.year, self.today.month)
        with self.refused("locked"):
            self.issue(self.mdf, "1")

    def test_posted_documents_and_history_cannot_change(self):
        doc = self.issue_ready()
        for action in (doc.save, doc.delete, doc.lines.first().save, doc.lines.first().delete,
                       StockMove.objects.first().save, StockMove.objects.first().delete,
                       CostObjectMaterial.objects.first().save):
            with self.assertRaises(ValidationError):
                action()

    def issue_ready(self):
        self.receive(self.mdf, "10", "100")
        return self.issue(self.mdf, "4")

    def test_post_twice_is_refused(self):
        doc = self.issue_ready()
        with self.refused("not possible"):
            self.do(doc)
        self.assertEqual(self.stock(self.mdf)[0], D("6"))

    def test_reverse_restores_everything(self):
        doc = self.issue_ready()
        with self.refused("reason"):
            self.do(doc, "reverse", by="factory_manager")
        with self.refused("permission"):
            self.do(doc, "reverse", reason="x")
        self.do(doc, "reverse", by="factory_manager", reason="wrong job")
        self.assertEqual(self.stock(self.mdf), (D("10"), D("1000")))
        self.assertEqual(bal("1141"), D("0"))
        self.assertEqual(services.at_cost_object(self.job, self.mdf), (D("0"), D("0")))
        self.assertAgrees()
        with self.refused("not possible"):
            self.do(doc, "reverse", by="factory_manager", reason="again")

    def test_reverse_refused_when_stock_was_used_or_cost_changed(self):
        first = self.receive(self.mdf, "10", "100")
        issue = self.issue(self.mdf, "4")
        with self.refused("already been used"):
            self.do(first, "reverse", by="accountant", reason="x")
        self.do(self.doc(MaterialReturn, (self.mdf, "1"), warehouse=self.raw, cost_center=self.job))
        with self.refused("already returned"):
            self.do(issue, "reverse", by="accountant", reason="x")
        a = self.receive(self.ply, "10", "100")
        self.receive(self.ply, "10", "200")
        self.issue(self.ply, "10")
        with self.refused("average cost"):
            self.do(a, "reverse", by="accountant", reason="x")
        self.assertAgrees()

    def test_reverse_every_type(self):
        self.receive(self.mdf, "10", "100")
        self.issue(self.mdf, "6")
        ret = self.do(self.doc(MaterialReturn, (self.mdf, "1"), warehouse=self.raw, cost_center=self.job))
        off = self.do(self.doc(OffcutReturn, (self.mdf, "1", {"piece_size": "1"}), warehouse=self.offcuts, cost_center=self.job))
        scr = self.doc(ScrapNote, (self.mdf, "1", {"scrap_reason": "defect"}), cost_center=self.job)
        self.do(scr, "submit")
        self.do(scr, "approve", by="factory_manager")
        trf = self.do(self.doc(StockTransfer, (self.mdf, "1"), warehouse=self.raw, to_warehouse=self.offcuts, reason="x"))
        rvl = self.doc(CostCorrection, (self.mdf, "0", "150"), by="accountant", warehouse=self.raw, reason="x")
        self.do(rvl, "submit", by="accountant")
        self.do(rvl, "approve", by="owner")
        for doc in (rvl, trf, scr, off, ret):
            self.do(doc, "reverse", by="accountant", reason="x")
            self.assertAgrees()
        self.assertEqual(self.stock(self.mdf), (D("4"), D("400")))
        self.assertEqual(self.stock(self.mdf, self.offcuts), (D("0"), D("0")))
        self.assertEqual((bal("1141"), bal("5103"), bal("5105")), (D("600"), D("0"), D("0")))

    def test_issue_over_plan_goes_to_factory_manager(self):
        self.receive(self.mdf, "10", "100")
        saved = list(hooks._CHECKS)
        self.addCleanup(lambda: hooks._CHECKS.__setitem__(slice(None), saved))
        hooks.register_check(lambda d: ["over the plan"] if any(l.quantity > 5 for l in d.lines.all()) else [])
        doc = self.issue(self.mdf, "6")
        self.assertEqual((doc.status, doc.approval_note), ("submitted", "over the plan"))
        self.assertEqual(self.stock(self.mdf)[0], D("10"))
        with self.refused("permission"):
            self.do(doc, "approve")
        self.do(doc, "send-back", by="factory_manager", reason="too many")
        self.assertEqual((doc.status, doc.approval_note), ("draft", "too many"))
        self.do(doc)
        self.do(doc, "approve", by="factory_manager")
        self.assertEqual((doc.status, doc.approved_by), ("posted", self.users["factory_manager"]))
        self.assertAgrees()

    def test_steps_are_audited_and_module_switch_blocks_them(self):
        self.issue_ready()
        self.assertTrue(AuditLog.objects.filter(summary__contains="post → posted").exists())
        ModuleSwitch.objects.filter(code="inventory").update(enabled=False)
        with self.refused("switched off"):
            self.issue(self.mdf, "1")

    def test_stock_accounts_refuse_manual_entries(self):
        CompanySettings.objects.update(allow_manual_entries=True)
        entry = ledger.create_draft(date=self.today, user=self.users["owner"], lines=[
            ledger.Line(Account.objects.get(code="1140"), debit=D(5)), ledger.Line(Account.objects.get(code="1101"), credit=D(5))])
        with self.assertRaisesMessage(ledger.LedgerError, "documents only"):
            ledger.post(entry, self.users["accountant"])

    def test_random_movements_always_agree_with_the_ledger(self):
        rng = random.Random(2027)
        done = []
        for _i in range(250):
            item, qty = rng.choice([self.mdf, self.ply]), str(D(rng.randint(1, 90000)) / 10000)
            kind = rng.randrange(7)
            try:
                with transaction.atomic():
                    if kind <= 1:
                        done.append(self.receive(item, qty, str(D(rng.randint(0, 9999999)) / 10000)))
                    elif kind == 2:
                        done.append(self.issue(item, qty, rng.choice([self.job, self.villa, self.factory])))
                    elif kind == 3:
                        done.append(self.do(self.doc(MaterialReturn, (item, qty), warehouse=self.raw, cost_center=self.job)))
                    elif kind == 4:
                        done.append(self.do(self.doc(OffcutReturn, (item, qty, {"piece_size": "1"}), warehouse=self.offcuts,
                                                     cost_center=self.job)))
                    elif kind == 5:
                        done.append(self.do(self.doc(StockTransfer, (item, qty), warehouse=self.raw,
                                                     to_warehouse=self.offcuts, reason="x")))
                    elif done:
                        self.do(rng.choice(done), "reverse", by="accountant", reason="x")
            except ValidationError:
                pass
        self.assertGreater(len(done), 80)
        self.assertAgrees()
        wip = sum((u.value for u in CostObjectMaterial.objects.filter(cost_center=self.job)), D(0))
        self.assertEqual(wip, bal("1141"))
        for b in StockBalance.objects.all():
            moves = StockMove.objects.filter(item=b.item, warehouse=b.warehouse)
            self.assertEqual((sum(m.quantity for m in moves), sum(m.value for m in moves)), (b.quantity, b.value))


class CountTests(Base, TestCase):
    def setUp(self):
        self.prepare()
        self.receive(self.mdf, "100", "100")
        self.receive(self.ply, "10", "50")

    def count(self, counted, **fields):
        doc = StockCount.objects.create(created_by=self.users["storekeeper"], warehouse=self.raw,
                                        **{"scope": "all", "date": self.today, **fields})
        self.do(doc, "prepare")
        for line in doc.lines.all():
            if line.item in counted:
                line.counted = D(counted[line.item])
                line.save()
        return doc

    def test_small_difference_posts_and_large_one_waits(self):
        doc = self.do(self.count({self.mdf: "98", self.ply: "10"}), "finish")   # exactly 2%
        self.assertEqual((doc.status, bal("5104")), ("posted", D("200")))
        doc = self.do(self.count({self.mdf: "95", self.ply: "11"}), "finish")
        self.assertEqual(doc.status, "submitted")
        self.assertEqual(self.stock(self.mdf)[0], D("98"))
        with self.refused("permission"):
            self.do(doc, "approve")
        self.do(doc, "approve", by="accountant")
        self.assertEqual((self.stock(self.mdf)[0], self.stock(self.ply)[0]), (D("95"), D("11")))
        self.assertEqual(bal("5104"), D("450"))   # 200 + 300 lost - 50 found
        self.assertAgrees()
        self.do(doc, "reverse", by="accountant", reason="x")
        self.assertEqual(bal("5104"), D("200"))
        self.assertAgrees()

    def test_large_value_needs_the_owner_and_gains_do_not_hide_losses(self):
        settings = CompanySettings.load()
        settings.purchasing_officer_limit, settings.manager_limit = D("100"), D("400")
        settings.save()
        doc = self.do(self.count({self.mdf: "97.5", self.ply: "15"}), "finish")   # -250 and +250, net 0
        self.assertEqual(doc.difference_value, D("0"))
        with self.refused("owner"):
            self.do(doc, "approve", by="accountant")
        self.do(doc, "approve", by="owner")
        self.assertAgrees()

    def test_every_item_must_be_counted_and_a_moved_item_recounted(self):
        with self.refused("not been counted"):
            self.do(self.count({self.mdf: "100"}), "finish")
        doc = self.count({self.mdf: "100", self.ply: "10"})
        self.issue(self.mdf, "1")
        with self.refused("moved after"):
            self.do(doc, "finish")

    def test_count_to_zero_and_top_items(self):
        doc = self.count({self.mdf: "0"}, scope="top", top_items=1)
        self.assertEqual([l.item for l in doc.lines.all()], [self.mdf])
        self.do(doc, "finish")
        self.do(doc, "approve", by="accountant")
        self.assertEqual(self.stock(self.mdf), (D("0"), D("0")))
        self.assertAgrees()


class SheetTests(Base, TestCase):
    def setUp(self):
        self.prepare()
        self.opening = self.doc(OpeningStock, warehouse=self.raw)

    def file(self, *rows, head=("Code / الكود", "Item", "Unit", "Quantity / الكمية", "Cost / التكلفة")):
        book = Workbook()
        book.active.append(head)
        for r in rows:
            book.active.append(r)
        out = BytesIO()
        book.save(out)
        return SimpleUploadedFile("x.xlsx", out.getvalue())

    def test_load_opening(self):
        f = self.file(("BD-1", "", "", 5, 1100), ("BD-2", "", "", None, 3))
        self.assertEqual(sheets.load_opening(self.opening, f, may_price=False), 1)
        self.assertIsNone(self.opening.lines.get().unit_cost)   # someone who cannot see costs cannot set them
        sheets.load_opening(self.opening, self.file(("BD-1", "", "", "1,250.5", 1100)), may_price=True)
        self.assertEqual((self.opening.lines.get().quantity, self.opening.lines.get().unit_cost), (D("1250.5"), D("1100")))

    def test_bad_files_load_nothing(self):
        sheets.load_opening(self.opening, self.file(("BD-1", "", "", 5, 1)), may_price=True)
        for rows, text in ((("NOPE", "", "", 5, 1), "unknown code"), (("BD-1", "", "", -5, 1), "cannot be read"),
                           (("BD-1", "", "", "NaN", 1), "cannot be read"), (("BD-1", "", "", "abc", 1), "cannot be read")):
            with self.refused(text):
                sheets.load_opening(self.opening, self.file(("BD-2", "", "", 1, 1), rows), may_price=True)
        with self.refused("repeated"):
            sheets.load_opening(self.opening, self.file(("BD-1", "", "", 1, 1), ("BD-1", "", "", 1, 1)), may_price=True)
        with self.refused("not an Excel"):
            sheets.load_opening(self.opening, SimpleUploadedFile("x.xlsx", b"hello"), may_price=True)
        with self.refused("needs the columns"):
            sheets.load_opening(self.opening, self.file(head=("a", "b")), may_price=True)
        self.assertEqual(self.opening.lines.get().item, self.mdf)

    def test_download_then_upload_count(self):
        self.receive(self.mdf, "10", "100")
        doc = StockCount.objects.create(created_by=self.users["storekeeper"], warehouse=self.raw, scope="all", date=self.today)
        self.do(doc, "prepare")
        self.client.force_login(self.users["storekeeper"])
        url = reverse("admin:inventory_stockcount_sheet", args=[doc.pk])
        book = load_workbook(BytesIO(self.client.get(url + "?download=1").content))
        self.assertEqual([c.value for c in book.active[2]][0], "BD-1")
        self.assertNotIn("Cost", str([c.value for c in book.active[1]]))
        book.active["D2"] = 9
        out = BytesIO()
        book.save(out)
        self.client.post(url, {"file": SimpleUploadedFile("c.xlsx", out.getvalue())})
        self.assertEqual(doc.lines.get().counted, D("9"))


class ScreenTests(Base, TestCase):
    """The same things through the browser screens, as each role."""

    def setUp(self):
        self.prepare()
        ModuleSwitch.objects.filter(code="inventory").update(enabled=True)
        ModuleSwitch.objects.update_or_create(code="purchasing", defaults={"enabled": False})   # goods receipts without orders

    def login(self, role):
        self.client.force_login(self.users[role])

    def form(self, *lines, **fields):
        data = {"date": self.today.isoformat(), "warehouse": self.raw.pk, "notes": "", "lines-TOTAL_FORMS": len(lines),
                "lines-INITIAL_FORMS": 0, **fields}
        for i, line in enumerate(lines):
            data.update({f"lines-{i}-{k}": v for k, v in line.items()})
        return data

    def test_storekeeper_saves_and_posts_an_issue_in_one_press(self):
        self.receive(self.mdf, "10", "1234.56")
        self.login("storekeeper")
        url = reverse("admin:inventory_materialissue_add")
        self.assertContains(self.client.get(url), "_step-post")
        response = self.client.post(url, self.form({"item": self.mdf.pk, "quantity": "4"}, cost_center=self.job.pk,
                                                   **{"_step-post": "Post"}), follow=True)
        doc = MaterialIssue.objects.get()
        self.assertEqual((doc.status, doc.created_by, doc.posted_by), ("posted",) + (self.users["storekeeper"],) * 2)
        self.assertNotContains(response, "4,938.24")   # 4 x 1,234.56 is hidden from the storekeeper
        self.assertNotContains(response, "_step-post")
        self.login("accountant")
        self.assertContains(self.client.get(reverse("admin:inventory_materialissue_change", args=[doc.pk])), "4,938.24")

    def test_required_fields_on_the_form(self):
        self.login("storekeeper")
        self.client.post(reverse("admin:inventory_materialissue_add"), self.form({"item": self.mdf.pk, "quantity": "4"}))
        self.assertEqual(MaterialIssue.objects.count(), 0)

    def test_pricing_person_cannot_change_quantities(self):
        doc = self.doc(GoodsReceipt, (self.mdf, "5"), warehouse=self.raw)
        line = doc.lines.get()
        self.login("accountant")
        url = reverse("admin:inventory_goodsreceipt_change", args=[doc.pk])
        data = self.form({"id": line.pk, "document": doc.pk, "item": self.ply.pk, "quantity": "500", "unit_cost": "10"},
                         **{"lines-INITIAL_FORMS": 1, "_step-post": "Post"})
        self.client.post(url, data)
        doc.refresh_from_db()
        self.assertEqual((doc.status, doc.total_value), ("posted", D("50")))
        self.assertEqual(self.stock(self.mdf)[0], D("5"))

    def test_edit_or_step_by_direct_link_is_refused(self):
        self.receive(self.mdf, "10", "100")
        doc = self.issue(self.mdf, "4")
        self.login("storekeeper")
        change = reverse("admin:inventory_materialissue_change", args=[doc.pk])
        self.assertEqual(self.client.post(change, self.form()).status_code, 403)
        step = reverse("admin:inventory_materialissue_step", args=[doc.pk, "reverse"])
        self.assertEqual(self.client.get(step).status_code, 405)
        self.client.post(step, {"reason": "x"})
        doc.refresh_from_db()
        self.assertEqual(doc.status, "posted")
        self.login("sales")
        self.assertEqual(self.client.post(step, {"reason": "x"}).status_code, 403)
        self.assertEqual(self.client.get(change).status_code, 403)

    def test_automatic_entry_cannot_be_reversed_on_the_ledger_screen(self):
        self.receive(self.mdf, "10", "100")
        self.login("accountant")
        self.client.post(reverse("admin:ledger_journalentry_changelist"), {
            "action": "reverse_selected", "_selected_action": [JournalEntry.objects.get().pk]})
        self.assertEqual(JournalEntry.objects.count(), 1)

    def test_every_screen_and_report_opens_for_every_role_without_leaking_costs(self):
        self.mdf.reorder_level = 50
        self.mdf.save()
        self.receive(self.mdf, "10", "1234.56")
        self.issue(self.mdf, "4")
        count = StockCount.objects.create(created_by=self.users["storekeeper"], warehouse=self.raw, scope="all", date=self.today)
        self.do(count, "prepare")
        docs = [("goodsreceipt", GoodsReceipt.objects.get().pk), ("materialissue", MaterialIssue.objects.get().pk),
                ("stockcount", count.pk)]
        names = [m._meta.model_name for m in workflow._STEPS if m.MODULE == "inventory"]
        secrets = ("1,234.56", "1234.56", "12,345.60", "12345.60", "7,407.36", "4,938.24")
        for role, user in self.users.items():
            self.login(role)
            for language in ("ar", "en"):
                self.client.cookies["django_language"] = language
                urls = [reverse("admin:index"), reverse("reports")]
                urls += [reverse(f"admin:inventory_{n}_changelist") for n in names + ["stockbalance"]
                         if user.has_perm(f"inventory.view_{n}")]
                urls += [reverse(f"admin:inventory_{n}_add") for n in names if user.has_perm(f"inventory.add_{n}")]
                for n, pk in docs:
                    if user.has_perm(f"inventory.view_{n}"):
                        urls += [reverse(f"admin:inventory_{n}_change", args=[pk]), reverse(f"admin:inventory_{n}_print", args=[pk])]
                from core.reports import visible_to
                for r in visible_to(user):
                    urls += [reverse("report", args=[r.key]), reverse("report", args=[r.key]) + "?format=xlsx"]
                for url in urls:
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200, (role, url))
                    if not user.has_perm("inventory.view_stock_value"):
                        text = response.content.decode() if "xlsx" not in url else " ".join(
                            str(c) for row in load_workbook(BytesIO(response.content)).active.values for c in row)
                        for secret in secrets:
                            self.assertNotIn(secret, text, (role, url))

    def test_count_is_blind(self):
        self.receive(self.mdf, "37", "100")
        doc = StockCount.objects.create(created_by=self.users["storekeeper"], warehouse=self.raw, scope="all", date=self.today)
        self.do(doc, "prepare")
        self.login("storekeeper")
        page = self.client.get(reverse("admin:inventory_stockcount_change", args=[doc.pk]))
        self.assertNotContains(page, "quantity in the system")
        self.assertNotContains(page, "<p>37</p>")

    def test_approver_sees_the_value_before_approving(self):
        self.receive(self.mdf, "10", "1100")
        self.issue(self.mdf, "4")
        doc = self.doc(ScrapNote, (self.mdf, "1.5", {"scrap_reason": "cutting"}), cost_center=self.job)
        self.do(doc, "submit")
        self.login("factory_manager")
        self.client.cookies["django_language"] = "ar"
        page = self.client.get(reverse("admin:inventory_scrapnote_change", args=[doc.pk]))
        self.assertContains(page, "≈ 1,650.00")
        self.assertContains(page, ">1.5<")   # the decimal mark is a point in Arabic too
        self.do(doc, "approve", by="factory_manager")
        self.assertEqual(doc.total_value, D("1650"))

    def test_accountant_can_add_a_job_order_to_issue_to(self):
        self.login("accountant")
        self.client.post(reverse("admin:core_costcenter_add"), {"code": "JOB-9", "name_ar": "مكتب", "kind": "job", "active": "on"})
        self.receive(self.mdf, "5", "100")
        self.issue(self.mdf, "2", CostCenter.objects.get(code="JOB-9"))
        self.assertEqual(bal("1141"), D("200"))

    def test_forbidden_reports(self):
        self.login("storekeeper")
        self.assertEqual(self.client.get(reverse("report", args=["stock-vs-ledger"])).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("report", args=["stock-on-hand"])).status_code, 302)

    def test_home_lists_what_waits_for_each_person(self):
        self.doc(GoodsReceipt, (self.mdf, "5"), warehouse=self.raw)
        self.login("accountant")
        self.client.cookies["django_language"] = "en"
        self.assertContains(self.client.get(reverse("admin:index")), "Goods receipts waiting for prices")
        self.login("storekeeper")
        self.assertNotContains(self.client.get(reverse("admin:index")), "Goods receipts waiting for prices")

    @override_settings(ESHRAKA_ENV="live")
    def test_module_starts_hidden_in_live(self):
        ModuleSwitch.objects.filter(code="inventory").delete()
        call_command("setup_modules", stdout=StringIO())
        self.login("storekeeper")
        self.assertEqual(self.client.get(reverse("admin:inventory_materialissue_changelist")).status_code, 403)
        self.assertEqual(self.client.get(reverse("report", args=["stock-on-hand"])).status_code, 403)


@skipUnless(connection.vendor == "postgresql", "row locks need PostgreSQL")
class TwoPeopleAtOnceTests(Base, TransactionTestCase):
    def test_same_stock_cannot_be_issued_twice(self):
        self.prepare()
        self.receive(self.mdf, "10", "100")
        docs = [self.doc(MaterialIssue, (self.mdf, "4"), warehouse=self.raw, cost_center=self.job) for _i in range(5)]
        results = []

        def work(doc):
            try:
                workflow.perform(doc, "post", self.users["storekeeper"])
                results.append("ok")
            except ValidationError:
                results.append("refused")
            finally:
                connection.close()

        threads = [threading.Thread(target=work, args=(d,)) for d in docs + docs[:1]]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(results.count("ok"), 2)
        self.assertEqual(self.stock(self.mdf), (D("2"), D("200")))
        self.assertAgrees()


class LongDocumentTests(Base, TestCase):
    def test_long_count_opens_quickly_and_is_filled_from_excel(self):
        self.prepare()
        group = self.mdf.group
        items = Material.objects.bulk_create([Material(code=f"X{i:04d}", name_ar="صنف", group=group) for i in range(150)])
        StockBalance.objects.bulk_create([StockBalance(item=i, warehouse=self.raw, quantity=1) for i in items])
        doc = StockCount.objects.create(created_by=self.users["storekeeper"], warehouse=self.raw, scope="all", date=self.today)
        self.do(doc, "prepare")
        self.client.force_login(self.users["storekeeper"])
        url = reverse("admin:inventory_stockcount_change", args=[doc.pk])
        with CaptureQueriesContext(connection) as queries:
            page = self.client.get(url)
        self.assertLess(len(queries), 100)   # not one query per line
        self.assertNotContains(page, 'name="lines-0-counted"')
        self.assertContains(page, "/sheet/")
        # Saving the screen keeps the lines, and the finish button still works.
        self.client.post(url, {"date": self.today.isoformat(), "warehouse": self.raw.pk, "scope": "all", "top_items": 50,
                               "notes": "x", "_step-finish": "x"})
        doc.refresh_from_db()
        self.assertEqual((doc.notes, doc.status, doc.lines.count()), ("x", "draft", 150))
