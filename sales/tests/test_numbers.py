"""Number ranges for suppliers, materials and customers."""

import threading
from io import BytesIO
from unittest import skipUnless

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from openpyxl import load_workbook

from core import numbering
from core.models import ItemGroup
from core.numbering import NumberRange
from features.models import ModuleSwitch
from inventory import sheets
from inventory.tests.test_inventory import Base
from materials.models import Material
from purchasing.models import Supplier
from sales.models import Customer


class NumberTests(Base, TestCase):
    def setUp(self):
        self.prepare()
        ModuleSwitch.objects.update_or_create(code="sales", defaults={"enabled": True})
        ModuleSwitch.objects.update_or_create(code="purchasing", defaults={"enabled": True})
        self.boards = ItemGroup.objects.get(code="BOARDS")

    def material(self, **kw):
        return Material.objects.create(**{"name_ar": "خامة", "group": self.boards, **kw})

    def test_each_type_takes_its_own_range(self):
        child = ItemGroup.objects.create(code="MDF", name_ar="MDF", parent=self.boards)
        loose = ItemGroup.objects.create(code="NEW", name_ar="جديد")
        self.assertEqual([m.code for m in (self.material(), self.material(), self.material(group=child), self.material(group=loose),
                                           self.material(kind="product"))], ["120001", "120002", "120003", "190001", "200001"])
        self.assertEqual([Supplier.objects.create(name_ar="م", kind=k).code for k in ("local", "foreign", "service", "local")],
                         ["500001", "550001", "580001", "500002"])
        self.assertEqual([Customer.objects.create(name_ar="ع", kind=k).code for k in ("person", "company")], ["300001", "350001"])

    def test_number_never_changes_and_a_used_one_is_skipped(self):
        first = self.material()
        first.group = ItemGroup.objects.get(code="VENEER")
        first.save()
        self.assertEqual(first.code, "120001")
        self.material(code="120002")
        self.assertEqual(self.material().code, "120003")

    def test_full_and_changed_range(self):
        row = NumberRange.objects.get(group=self.boards)
        NumberRange.objects.filter(pk=row.pk).update(last=120002)
        self.material(), self.material()
        row.refresh_from_db()
        self.assertEqual((row.left, row.upcoming, row.nearly_full), (0, None, True))
        with self.assertRaises(ValidationError):
            self.material()
        with self.assertRaises(ValidationError):
            Material(name_ar="x", group=self.boards).full_clean()
        row.first, row.last = 700001, 700010
        row.full_clean()
        row.save()
        self.assertEqual(self.material().code, "700001")

    def test_ranges_cannot_overlap_or_be_wrong(self):
        good = dict(object="material", category="group", group=ItemGroup.objects.create(code="N", name_ar="ن"), first=180001, last=189999)
        NumberRange(**good).full_clean()
        for change in ({"first": 170500}, {"last": 180000}, {"last": 1800000}, {"group": self.boards}, {"group": None},
                       {"object": "supplier"}):
            with self.assertRaises(ValidationError, msg=change):
                NumberRange(**{**good, **change}).full_clean()

    def test_old_codes_become_old_numbers(self):
        Material.objects.filter(pk__in=[self.mdf.pk, self.ply.pk]).delete()
        numbers = [self.material(code=c).pk for c in ("BD-2", "BD-10", "120001")]
        numbering.renumber(Material, NumberRange, lambda m: NumberRange.choose("material", *m.range_key()))
        rows = {m.pk: (m.old_code, m.code) for m in Material.objects.all()}
        self.assertEqual([rows[pk] for pk in numbers], [("BD-2", "120004"), ("BD-10", "120003"), ("120001", "120002")])
        self.assertEqual(self.material().code, "120005")
        self.assertIsNone(NumberRange.objects.get(object="customer", category="person").current or None)
        numbering.seed_ranges(NumberRange, ItemGroup)
        self.assertEqual(NumberRange.objects.count(), 16)

    def test_excel_sheets_with_old_or_new_codes(self):
        a, b = self.material(old_code="BD-0017"), self.material(old_code="BD-0018")
        book = load_workbook(BytesIO(sheets.blank_sheet([(a, 5, None), (b, 6, None)], with_cost=False)))
        self.assertEqual([c.value for c in book.active[2]][-1], "BD-0017")
        book.active["A2"] = "BD-0017"

        def read():
            out = BytesIO()
            book.save(out)
            return [(i, q) for i, q, _c in sheets.read_sheet(SimpleUploadedFile("a.xlsx", out.getvalue()))]

        self.assertEqual(read(), [(a, 5), (b, 6)])
        book.active["A3"] = a.code                                     # the same item by its two numbers
        with self.assertRaises(ValidationError):
            read()

    def test_screens(self):
        item = self.material(old_code="BD-0017")
        post = {"kind": "person", "name_ar": "أحمد", "code": "999", "active": "on"}
        for role, status in (("sales", 200), ("accountant", 403), ("storekeeper", 403)):
            self.client.force_login(self.users[role])
            self.assertEqual(self.client.get(reverse("admin:sales_customer_add")).status_code, status, role)
        self.client.force_login(self.users["sales"])
        self.client.post(reverse("admin:sales_customer_add"), post)
        customer = Customer.objects.get()
        self.assertEqual(customer.code, "300001")                      # a typed number is ignored
        self.assertContains(self.client.get(reverse("admin:sales_customer_change", args=[customer.pk])), "300001")
        self.assertEqual(self.client.get(reverse("admin:core_numberrange_changelist")).status_code, 403)
        self.client.force_login(self.users["storekeeper"])
        self.assertContains(self.client.get(reverse("admin:materials_material_changelist"), {"q": "BD-0017"}), item.code)
        found = self.client.get(reverse("admin:autocomplete"), {
            "term": "BD-0017", "app_label": "inventory", "model_name": "stockline", "field_name": "item"})
        self.assertEqual([r["id"] for r in found.json()["results"]], [str(item.pk)])
        self.assertEqual(self.client.get(reverse("admin:materials_material_add")).status_code, 200)
        NumberRange.objects.filter(group=self.boards).update(last=120001)
        self.client.post(reverse("admin:materials_material_add"), {
            "kind": "material", "name_ar": "x", "group": self.boards.pk, "purchase_factor": "1"})   # full: message, not a crash
        self.assertFalse(Material.objects.filter(name_ar="x").exists())
        self.client.force_login(self.users["accountant"])
        row = NumberRange.objects.get(group=self.boards)
        self.assertEqual(self.client.get(reverse("admin:core_numberrange_changelist")).status_code, 200)
        self.assertEqual(self.client.post(reverse("admin:core_numberrange_change", args=[row.pk]), {"first": 1, "last": 2}).status_code, 403)
        ModuleSwitch.objects.filter(code="sales").update(enabled=False)
        self.assertNotEqual(self.client.get(reverse("admin:sales_customer_changelist")).status_code, 200)


@skipUnless(connection.vendor == "postgresql", "needs row locks")
class TwoPeopleAtOnceTests(Base, TransactionTestCase):
    def test_no_number_twice(self):
        self.prepare()
        codes, gate = [], threading.Barrier(4)

        def run():
            try:
                gate.wait()
                codes.extend(Customer.objects.create(name_ar="ع").code for _n in range(5))
            finally:
                connection.close()

        threads = [threading.Thread(target=run) for _n in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(codes), [str(300001 + n) for n in range(20)])
