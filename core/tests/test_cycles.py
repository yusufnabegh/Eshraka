"""Whole cycles through the real screens: every person signs in with their own
role, opens the page, fills the form and presses a button that is really there.
After every press, stock, suppliers, deposits, VAT and money are compared with
the accounts."""

from decimal import Decimal
from html.parser import HTMLParser

from django.apps import apps
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Sum
from django.test import Client, TestCase
from django.urls import reverse

from core import launchpad
from core.document_admin import COST_COLUMNS, DocumentAdmin
from core.documents import Status
from core.home import for_user
from core.reports import visible_to
from core.models import UnitOfMeasure
from features.models import ModuleSwitch
from inventory.models import (CostObjectMaterial, MaterialIssue, MaterialReturn, OffcutReturn, OpeningStock,
                              ScrapNote, ScrapReason, StockBalance, StockCount, StockMove, StockTransfer)
from inventory.services import compare_with_ledger as stock_control
from inventory.tests.test_inventory import Base, bal
from ledger import services as ledger
from ledger.models import Account, FiscalPeriod
from materials.models import Material
from posting.models import AccountMapping
from purchasing.models import (PurchaseOrder, PurchaseRequest, Receipt, Supplier, SupplierDeposit, SupplierInvoice,
                               SupplierPayment)
from purchasing.reports import statement_rows
from purchasing.services import compare_with_ledger as supplier_control
from sales.models import Customer

D = Decimal


class Page(HTMLParser):
    """The forms of a page: what a browser would send, and which buttons it offers."""

    def __init__(self, html):
        super().__init__()
        self.forms, self.form, self.select, self.area = [], None, None, None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.form = {"action": a.get("action", ""), "values": {}, "buttons": set()}
            self.forms.append(self.form)
        elif self.form is None:
            return
        elif tag == "input" and a.get("name"):
            kind = a.get("type", "text")
            if kind == "submit":
                self.form["buttons"].add(a["name"])
            elif kind not in ("checkbox", "radio") or "checked" in a:
                self.form["values"][a["name"]] = a.get("value", "on" if kind == "checkbox" else "")
        elif tag == "select":
            self.select = a.get("name")
            self.form["values"][self.select] = ""
        elif tag == "option" and self.select and "selected" in a:
            self.form["values"][self.select] = a.get("value", "")
        elif tag == "textarea":
            self.area = a.get("name")
            self.form["values"][self.area] = ""

    def handle_data(self, data):
        if self.area:
            self.form["values"][self.area] += data

    def handle_endtag(self, tag):
        if tag == "form":
            self.form = None
        elif tag == "select":
            self.select = None
        elif tag == "textarea":
            self.area = None


def screen(doc_or_model, action="change"):
    meta = doc_or_model._meta
    args = [doc_or_model.pk] if action in ("change", "print") else []
    return reverse(f"admin:{meta.app_label}_{meta.model_name}_{action}", args=args)


class Screens(Base):
    def setUp(self):
        self.prepare()
        for code in ("inventory", "purchasing", "sales"):
            ModuleSwitch.objects.update_or_create(code=code, defaults={"enabled": True})
        admin = get_user_model().objects.create_user("system_admin", password="x", is_staff=True)
        admin.groups.add(Group.objects.get(name="system_admin"))
        self.users["system_admin"] = admin
        self.people = {}
        for role, user in self.users.items():
            self.people[role] = Client(headers={"accept-language": "en"})
            self.people[role].force_login(user)

    # A person at the screen ---------------------------------------------------

    def fill(self, by, url, button, lines=(), refused=None, **values):
        """Open a page, fill it, press a button. Returns the page that follows."""
        client = self.people[by]
        page = client.get(url)
        self.assertEqual(page.status_code, 200, f"{by} cannot open {url}")
        form = next((f for f in Page(page.content.decode()).forms if button in f["buttons"]), None)
        self.assertIsNotNone(form, f"{by} has no button {button} on {url}")
        data = {**form["values"], **values}
        for i, line in enumerate(lines):
            data.update({f"lines-{i}-{name}": value for name, value in line.items()})
        if lines:
            data["lines-TOTAL_FORMS"] = max(int(data["lines-TOTAL_FORMS"]), len(lines))
        data = {k: getattr(v, "pk", v) for k, v in data.items()}
        return self.after(client.post(url, {**data, button: "1"}, follow=True), refused)

    def press(self, by, doc, step, reason=None, refused=None):
        """A button outside the form (approve, reverse, ...)."""
        client = self.people[by]
        url = reverse(f"admin:{doc._meta.app_label}_{doc._meta.model_name}_step", args=[doc.pk, step])
        page = Page(client.get(screen(doc)).content.decode())
        form = next((f for f in page.forms if f["action"] == url), None)
        if form is None:   # a draft shows its buttons inside the form
            return self.fill(by, screen(doc), f"_step-{step}", refused=refused)
        self.assertEqual("reason" in form["values"], reason is not None, "reason box")
        return self.after(client.post(url, {"reason": reason} if reason else {}, follow=True), refused)

    def after(self, page, refused):
        self.assertEqual(page.status_code, 200)
        if "adminform" in page.context:
            form = page.context["adminform"].form
            sets = page.context.get("inline_admin_formsets") or []
            problems = [form.errors, *[e for s in sets for e in s.formset.errors], *[s.formset.non_form_errors() for s in sets]]
            self.assertFalse(any(problems), problems) if page.request["REQUEST_METHOD"] == "POST" else None
        said = [(m.level_tag, str(m)) for m in page.context["messages"]]
        errors = " ".join(text for tag, text in said if tag == "error")
        if refused is None:
            self.assertEqual(errors, "")
        else:
            self.assertIn(refused, errors)
        self.agree()
        return " ".join(text for _tag, text in said)

    def no_button(self, by, doc, step):
        html = self.people[by].get(screen(doc)).content.decode()
        self.assertNotIn(f"/do/{step}/", html)
        self.assertNotIn(f"_step-{step}\"", html)

    def last(self, model):
        return model.objects.order_by("-pk").first()

    def is_now(self, doc, status):
        doc.refresh_from_db()
        self.assertEqual(doc.status, status, doc)

    # Everything against the accounts ---------------------------------------------

    def agree(self):
        rows = ledger.trial_balance()
        self.assertEqual(sum(d for _a, d, _c in rows), sum(c for _a, _d, c in rows))
        for account, documents, books in [*stock_control(), *supplier_control()]:
            self.assertEqual(documents, books, account)
        jobs = CostObjectMaterial.objects.filter(cost_center__kind="job").aggregate(v=Sum("value"))["v"] or 0
        self.assertEqual(jobs, bal("1141"))
        posted = SupplierInvoice.objects.filter(status=Status.POSTED)
        self.assertEqual(posted.aggregate(v=Sum("vat"))["v"] or 0, bal("1120"))
        for supplier in Supplier.objects.all():
            shown = statement_rows(None, {"supplier": supplier})
            due = sum((i.open_amount for i in supplier.invoices.all()), D(0))
            held = sum((d.open_amount for d in SupplierDeposit.objects.filter(order__supplier=supplier)), D(0))
            self.assertEqual(shown[-1][-1] if shown else 0, due - held)
        paid = {"bank": D(0), "cash": D(0)}
        for p in SupplierPayment.objects.filter(status=Status.POSTED):
            paid[p.method] += p.total - p.withheld
        for d in SupplierDeposit.objects.filter(status=Status.POSTED):
            paid[d.method] += d.amount - d.returned
        self.assertEqual((bal("1102"), bal("1101")), (-paid["bank"], -paid["cash"]))
        kept = SupplierPayment.objects.filter(status=Status.POSTED).aggregate(v=Sum("withheld"))["v"] or 0
        self.assertEqual(kept, bal("2111"))
        for b in StockBalance.objects.all():
            moved = StockMove.objects.filter(item=b.item, warehouse=b.warehouse).aggregate(q=Sum("quantity"), v=Sum("value"))
            self.assertEqual((moved["q"] or 0, moved["v"] or 0), (b.quantity, b.value))

    def waiting(self, role):
        return {str(a["label"]) for a in for_user(self.users[role])[1]}

    # Master data -----------------------------------------------------------------

    def set_up_master_data(self):
        self.fill("purchasing", screen(Supplier, "add"), "_save", name_ar="أخشاب النيل", bank_account="EG12", payment_days="30")
        self.supplier = self.last(Supplier)
        self.assertEqual(self.supplier.code, "500001")
        self.assertIn("Suppliers waiting for your approval", self.waiting("accountant"))
        self.approve_supplier()
        self.fill("storekeeper", screen(Material, "add"), "_save", name_ar="زان", group=self.mdf.group, unit=self.mdf.unit)
        self.beech = self.last(Material)
        self.assertEqual(self.beech.code[:2], "12")
        self.fill("sales", screen(Customer, "add"), "_save", name_ar="عميل")
        self.assertEqual(self.last(Customer).code, "300001")

    def approve_supplier(self):
        self.after(self.people["accountant"].post(screen(Supplier, "changelist"), {
            "action": "approve_selected", "_selected_action": [self.supplier.pk]}, follow=True), None)
        self.supplier.refresh_from_db()
        self.assertTrue(self.supplier.approved)

    # Steps used by several cycles ----------------------------------------------------

    def new_order(self, *lines, approver="owner", **fields):
        self.fill("purchasing", screen(PurchaseOrder, "add"), "_step-confirm", supplier=self.supplier, lines=[
            {"item": item, "quantity": q, "unit_price": p, "price_reason": "agreed"} for item, q, p in lines], **fields)
        order = self.last(PurchaseOrder)
        self.is_now(order, Status.SUBMITTED)
        self.press(approver, order, "approve")
        self.is_now(order, Status.APPROVED)
        return order

    def receive_goods(self, order, *quantities, refused=None):
        self.press("storekeeper", order, "receive")
        receipt = self.last(Receipt)
        self.fill("storekeeper", screen(receipt), "_step-post", [{"quantity": q} for q in quantities], refused,
                  delivery_note="DN-7")
        receipt.refresh_from_db()
        return receipt

    def enter_invoice(self, order, number, refused=None, prices=(), extra="0", vat=None):
        self.press("accountant", order, "invoice")
        invoice = self.last(SupplierInvoice)
        lines = list(invoice.lines.all())
        for line, price in zip(lines, prices):
            line.unit_price = D(price)
        net = sum((line.quantity * line.unit_price for line in lines), D(extra))
        vat = (net * D("0.14")).quantize(D("0.01")) if vat is None else D(vat)
        self.fill("accountant", screen(invoice), "_step-post", [{"unit_price": line.unit_price} for line in lines], refused,
                  supplier_number=number, extra_cost=extra, vat=vat, paper_total=(net + vat).quantize(D("0.01")))
        invoice.refresh_from_db()
        return invoice

    def enter_invoice_and_message(self, order, number, **kw):
        self.press("accountant", order, "invoice")
        invoice = self.last(SupplierInvoice)
        prices, extra = kw["prices"], D(kw["extra"])
        net = sum((line.quantity * D(p) for line, p in zip(invoice.lines.all(), prices)), extra)
        vat = (net * D("0.14")).quantize(D("0.01"))
        return self.fill("accountant", screen(invoice), "_step-post", [{"unit_price": p} for p in prices],
                         supplier_number=number, extra_cost=extra, vat=vat, paper_total=(net + vat).quantize(D("0.01")))

    def pay_invoice(self, invoice, approved_by=None, **fields):
        self.press("accountant", invoice, "pay")
        payment = self.last(SupplierPayment)
        self.fill("accountant", screen(payment), "_step-post", **{"reference": "TR-1", **fields})
        if approved_by:
            self.is_now(payment, Status.SUBMITTED)
            self.no_button("accountant", payment, "approve")
            self.assertIn("Payments waiting for your approval", self.waiting(approved_by))
            self.press(approved_by, payment, "approve")
        self.is_now(payment, Status.POSTED)
        return payment


class CycleTests(Screens, TestCase):
    def test_purchase_to_job_order(self):
        """Request, approval, order, two receipts, invoice, payment; then issue, return, offcut, scrap, count, month lock."""
        self.set_up_master_data()
        self.fill("storekeeper", screen(OpeningStock, "add"), "_save", [{"item": self.mdf, "quantity": "10"}])
        opening = self.last(OpeningStock)
        self.no_button("storekeeper", opening, "post")
        self.fill("accountant", screen(opening), "_step-post", [{"unit_cost": "900"}])
        self.is_now(opening, Status.POSTED)

        self.fill("factory_manager", screen(PurchaseRequest, "add"), "_step-submit", [{"item": self.mdf, "quantity": "50"}],
                  for_stock="on")
        request = self.last(PurchaseRequest)
        self.assertEqual((request.status, request.estimated_total, request.approval_level), (Status.SUBMITTED, D(45000), "manager"))
        self.press("factory_manager", request, "approve", refused="another person")
        self.press("purchasing", request, "approve", refused="approved by the factory manager")
        self.assertIn("Purchase requests waiting for your approval", self.waiting("accountant"))
        self.press("accountant", request, "approve")
        self.assertIn("Approved requests to order", self.waiting("purchasing"))
        self.press("purchasing", request, "order")
        order = self.last(PurchaseOrder)
        self.fill("purchasing", screen(order), "_step-confirm", supplier=self.supplier)
        self.is_now(order, Status.APPROVED)
        self.is_now(request, Status.CLOSED)

        first = self.receive_goods(order, "30")
        self.assertEqual(self.stock(self.mdf), (D(40), D(36000)))
        self.receive_goods(order, "20")
        self.is_now(order, Status.CLOSED)
        self.assertEqual(bal("2102"), D(45000))
        invoice = self.enter_invoice(order, "INV-1")
        self.assertEqual((invoice.status, invoice.total, bal("2102")), (Status.POSTED, D(51300), D(0)))
        self.press("accountant", first, "reverse", "wrong", refused="Reverse the invoice first")
        payment = self.pay_invoice(invoice, approved_by="owner", withheld="450")
        self.assertEqual((payment.total, bal("2101"), bal("1102")), (D(51300), D(0), D(-50850)))
        self.press("accountant", invoice, "reverse", "wrong", refused="Reverse the payment first")

        self.fill("storekeeper", screen(MaterialIssue, "add"), "_step-post", [{"item": self.mdf, "quantity": "20"}], cost_center=self.job)
        self.fill("storekeeper", screen(MaterialReturn, "add"), "_step-post", [{"item": self.mdf, "quantity": "2"}], cost_center=self.job)
        self.fill("workshop_supervisor", screen(OffcutReturn, "add"), "_save",
                  [{"item": self.mdf, "quantity": "1", "piece_size": "60x40", "grade": "A"}], cost_center=self.job)
        self.press("storekeeper", self.last(OffcutReturn), "post")
        self.fill("workshop_supervisor", screen(ScrapNote, "add"), "_step-submit",
                  [{"item": self.mdf, "quantity": "3", "scrap_reason": ScrapReason.values[0]}], cost_center=self.job)
        self.press("factory_manager", self.last(ScrapNote), "approve")
        self.assertEqual((bal("1141"), bal("1143"), bal("5103")), (D(14 * 900), D(900), D(2700)))
        self.fill("storekeeper", screen(MaterialIssue, "add"), "_step-post", [{"item": self.mdf, "quantity": "5"}], cost_center=self.villa)
        self.assertEqual(bal("5102"), D(4500))
        self.fill("storekeeper", screen(StockTransfer, "add"), "_step-post", [{"item": self.mdf, "quantity": "1"}],
                  to_warehouse=self.offcuts, reason="damaged")

        self.fill("storekeeper", screen(StockCount, "add"), "_step-prepare")
        count = self.last(StockCount)
        self.fill("storekeeper", screen(count), "_step-finish", [{"counted": "30"}])
        self.is_now(count, Status.SUBMITTED)                    # 36 in the books: more than 2% missing
        self.press("accountant", count, "approve")
        self.assertEqual((self.stock(self.mdf), bal("5104")), ((D(30), D(27000)), D(5400)))
        self.lock_month()

    def lock_month(self):
        period = FiscalPeriod.objects.get(year=self.today.year, month=self.today.month)
        self.after(self.people["accountant"].post(screen(FiscalPeriod, "changelist"), {
            "action": "lock_selected", "_selected_action": [period.pk]}, follow=True), None)
        self.fill("storekeeper", screen(MaterialIssue, "add"), "_step-post", [{"item": self.mdf, "quantity": "1"}],
                  refused="locked", cost_center=self.job)
        payment = SupplierPayment.objects.get(status=Status.POSTED)
        self.press("accountant", payment, "reverse", "late", refused="locked")
        self.is_now(payment, Status.POSTED)

    def test_deposit_cycle_undone_from_the_end_to_the_start(self):
        """Order with 40% deposit, invoice dearer than agreed, transport, payment; then every document is reversed."""
        self.set_up_master_data()
        order = self.new_order((self.mdf, "40", "1000"), (self.ply, "10", "2000"), deposit_percent="40")
        self.assertEqual(order.with_vat, D(68400))
        self.press("accountant", order, "deposit")
        deposit = self.last(SupplierDeposit)
        self.assertEqual(deposit.amount, D(27360))
        self.fill("accountant", screen(deposit), "_step-post", refused="allows only", reference="CHQ-1", amount="27360.01")
        self.fill("accountant", screen(deposit), "_step-post", reference="CHQ-1", amount="27360")
        self.is_now(deposit, Status.SUBMITTED)
        self.press("owner", deposit, "send-back", "check the bank first")
        self.fill("accountant", screen(deposit), "_step-post")
        self.press("owner", deposit, "approve")
        self.assertEqual((bal("1130"), bal("1102")), (D(27360), D(-27360)))
        self.press("purchasing", order, "cancel", "changed our mind", refused="deposit")

        receipt = self.receive_goods(order, "40", "10")
        self.assertIn("does not match", self.enter_invoice_and_message(order, "N-55", prices=("1050", "2000"), extra="600"))
        invoice = self.last(SupplierInvoice)
        self.no_button("accountant", invoice, "accept")
        self.press("purchasing", invoice, "accept", "price list changed")
        self.is_now(invoice, Status.APPROVED)
        self.press("accountant", invoice, "post-accepted")
        self.assertEqual((bal("2102"), bal("1130")), (D(0), D(0)))
        invoice.refresh_from_db()
        invoice_total = D(71364)
        self.assertEqual((invoice.total, invoice.deposit_used, bal("2101")), (invoice_total, D(27360), invoice_total - 27360))
        self.assertEqual(bal("1140"), D(62600))
        payment = self.pay_invoice(invoice, approved_by="owner")
        self.assertEqual((bal("2101"), bal("1102")), (D(0), -invoice_total))

        self.press("accountant", deposit, "reverse", "x", refused="Reverse the invoice first")
        self.press("accountant", payment, "reverse", "wrong bank")
        self.press("accountant", invoice, "reverse", "wrong prices")
        self.assertEqual((bal("1130"), bal("2101"), bal("1120"), bal("2102")), (D(27360), D(0), D(0), D(60000)))
        again = self.enter_invoice(order, "N-55")                  # same paper, corrected
        self.assertEqual((again.status, again.total, again.deposit_used), (Status.POSTED, D(68400), D(27360)))
        self.press("accountant", again, "reverse", "test")
        self.press("accountant", receipt, "reverse", "never came")
        self.is_now(order, Status.APPROVED)
        self.press("accountant", deposit, "return", "supplier cannot deliver")
        self.press("accountant", deposit, "undo-return", "bank refused it")
        self.press("accountant", deposit, "return", "came in cash later")
        self.press("purchasing", order, "cancel", "supplier cannot deliver")
        self.is_now(order, Status.CANCELLED)
        self.assertTrue(all(d == c for _a, d, c in ledger.trial_balance()))

    def test_part_delivery_closed_short(self):
        """Two part deliveries with an invoice each, the deposit used by the first, the rest never comes."""
        self.set_up_master_data()
        order = self.new_order((self.mdf, "100", "100"), approver="factory_manager", deposit_percent="50")
        self.press("accountant", order, "deposit")
        self.fill("accountant", screen(self.last(SupplierDeposit)), "_step-post", method="cash")
        self.receive_goods(order, "30")
        one = self.enter_invoice(order, "P-1")
        self.assertEqual((one.total, one.deposit_used, one.open_amount), (D(3420), D(3420), D(0)))
        self.no_button("accountant", one, "pay")
        self.receive_goods(order, "40", )
        two = self.enter_invoice(order, "P-2")
        self.assertEqual((two.deposit_used, two.open_amount), (D(2280), D(2280)))
        self.press("purchasing", order, "close", "the rest will not come")
        self.pay_invoice(two)
        self.assertEqual((bal("1130"), bal("2101"), bal("2102"), bal("1101"), bal("1102")),
                         (D(0), D(0), D(0), D(-5700), D(-2280)))
        # New bank details stop payments until the accountant approves the supplier again.
        self.fill("purchasing", screen(self.supplier), "_save", bank_account="EG99")
        self.supplier.refresh_from_db()
        self.assertFalse(self.supplier.approved)


class LinksStayTests(Screens, TestCase):
    """Setup screens cannot break the link between documents and accounts, and corrections work after stock was used."""

    def setUp(self):
        super().setUp()
        self.supplier = Supplier.objects.create(name_ar="مورد", approved=True)

    def cannot_save(self, by, record, text, **values):
        url = screen(record)
        form = next(f for f in Page(self.people[by].get(url).content.decode()).forms if "_save" in f["buttons"])
        page = self.people[by].post(url, {**form["values"], **values, "_save": "1"})
        self.assertEqual(page.status_code, 200)
        self.assertIn(text, page.context["adminform"].form.errors.as_text())

    def test_setup_cannot_change_under_the_documents(self):
        def account(code):
            return Account.objects.get(code=code)

        def mapping(key):
            return AccountMapping.objects.get(key=key)

        self.fill("accountant", screen(mapping("grni")), "_save", account=account("2130").pk)     # nothing posted yet
        self.fill("accountant", screen(mapping("grni")), "_save", account=account("2102").pk)
        self.fill("system_admin", screen(self.raw), "_save", kind="finished")
        self.fill("system_admin", screen(self.raw), "_save", kind="raw")
        order = self.new_order((self.mdf, "10", "100"))
        self.receive_goods(order, "10")
        self.issue(self.mdf, "4")
        for kind in ("scrap", "project_site"):
            self.cannot_save("system_admin", self.raw, "kind cannot change", kind=kind)
        self.fill("system_admin", screen(self.raw), "_save", name_ar="مخزن الخامات الرئيسي")
        self.cannot_save("accountant", self.job, "kind cannot change", kind="project")
        self.cannot_save("accountant", mapping("inventory_raw"), "cannot change", account=account("1201").pk)
        self.cannot_save("accountant", mapping("grni"), "cannot change", account=account("2130").pk)
        self.cannot_save("accountant", account("2102"), "cannot change", type="asset", parent=account("11").pk)
        self.cannot_save("accountant", account("2102"), "cannot change", is_group="on")
        box = UnitOfMeasure.objects.exclude(pk=self.mdf.unit_id).first()
        self.cannot_save("storekeeper", self.mdf, "unit cannot change", unit=box.pk)
        Material.objects.filter(pk=self.mdf.pk).update(unit_assumed=True)
        self.fill("storekeeper", screen(self.mdf), "_save", unit=box)

    def test_locked_month_cannot_be_moved(self):
        ledger.lock_period(self.today.year, self.today.month)
        period = FiscalPeriod.objects.get()
        self.people["accountant"].post(screen(period), {"year": "2001", "month": "1", "_save": "1"})
        period.refresh_from_db()
        self.assertEqual((period.year, period.month, period.locked), (self.today.year, self.today.month, True))

    def test_invoice_reversed_after_its_material_was_used(self):
        for price, used, left, difference in (("120", "10", 0, -200), ("80", "10", 0, 200), ("120", "4", 600, -80), ("120", None, 1000, 0)):
            with self.subTest(price=price, used=used), transaction.atomic():
                order = self.new_order((self.mdf, "10", "100"))
                self.receive_goods(order, "10")
                self.enter_invoice_and_message(order, "W-1", prices=(price,), extra="0")
                invoice = self.last(SupplierInvoice)
                self.press("purchasing", invoice, "accept", "agreed by phone")
                self.press("accountant", invoice, "post-accepted")
                if used:
                    self.issue(self.mdf, used)
                self.press("accountant", invoice, "reverse", "wrong price")
                self.assertEqual((self.stock(self.mdf)[1], bal("5106"), bal("2101")), (D(left), D(difference), D(0)))
                self.assertEqual(self.enter_invoice(order, "W-1").status, Status.POSTED)
                transaction.set_rollback(True)

    def test_dearer_item_cannot_hide_behind_a_cheaper_one(self):
        order = self.new_order((self.mdf, "100", "1000"), (self.ply, "100", "1000"))
        self.receive_goods(order, "100", "100")
        self.enter_invoice_and_message(order, "H-1", prices=("1500", "500"), extra="0")
        invoice = self.last(SupplierInvoice)
        self.press("purchasing", invoice, "accept", "fine", refused="approved by the factory manager")
        self.press("factory_manager", invoice, "accept", "supplier swapped the prices")


class CostsStayHiddenTests(Screens, TestCase):
    """Every page of every screen, opened by typing its address, by everyone who may not see costs."""

    def pages_of(self, model, page):
        name = f"admin:{model._meta.app_label}_{model._meta.model_name}"
        addresses = [reverse(f"{name}_changelist"), reverse(f"{name}_add")]
        for record in model._base_manager.order_by("-pk")[:5]:
            addresses += [reverse(f"{name}_{kind}", args=[record.pk]) for kind in ("change", "history", "delete")]
            if isinstance(page, DocumentAdmin):
                addresses.append(reverse(f"{name}_print", args=[record.pk]))
        return addresses

    def test_no_page_shows_a_cost(self):
        self.set_up_master_data()
        self.mdf.purchase_price = D("1313.13")
        self.mdf.save()
        order = self.new_order((self.mdf, "10", "1234.56"), deposit_percent="40")
        self.press("accountant", order, "deposit")
        self.fill("accountant", screen(self.last(SupplierDeposit)), "_step-post", reference="CHQ")
        self.receive_goods(order, "10")
        self.pay_invoice(self.enter_invoice(order, "S-1"))
        self.issue(self.mdf, "3")
        self.fill("storekeeper", screen(ScrapNote, "add"), "_step-submit",
                  [{"item": self.mdf, "quantity": "1", "scrap_reason": ScrapReason.values[0]}], cost_center=self.job)
        self.fill("storekeeper", screen(StockCount, "add"), "_step-prepare")
        self.fill("storekeeper", screen(self.last(StockCount)), "_step-finish", [{"counted": "5"}])
        self.fill("factory_manager", screen(PurchaseRequest, "add"), "_step-submit", [{"item": self.mdf, "quantity": "7"}], for_stock="on")

        secrets, card_prices = set(), set()
        for model in apps.get_models():
            for field in model._meta.concrete_fields:
                if field.name in COST_COLUMNS | {"debit", "credit", "balance_value", "received_value", "invoiced_value"}:
                    into = card_prices if model is Material else secrets
                    into.update(abs(v) for v in model._base_manager.values_list(field.name, flat=True) if v)
        secrets.add(D("1234.56"))
        looked = 0
        for role in self.users:
            user = get_user_model().objects.get(username=role)      # without remembered permissions
            if user.has_perm("inventory.view_stock_value"):
                continue
            hidden = {f"{v:.2f}" for v in secrets | (set() if user.has_perm("materials.view_material_price") else card_prices) if v > 100}
            plain_pages = [reverse("admin:index"), reverse("reports"), *(reverse("space", args=[key]) for key in launchpad._SPACES)]
            plain_pages += [reverse("report", args=[r.key]) for r in visible_to(user)]
            for model, page in [(None, None), *admin.site._registry.items()]:
                addresses = plain_pages if model is None else self.pages_of(model, page)
                for address in addresses:
                    response = self.people[role].get(address, follow=True)
                    if response.status_code != 200:
                        continue
                    looked += 1
                    text = response.content.decode().replace(",", "")
                    with self.subTest(role=role, address=address):
                        self.assertEqual([s for s in hidden if s in text], [])
        self.assertGreater(looked, 150)
