from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from core.models import AuditLog, ItemGroup
from materials.importer import COLUMNS, ESTIMATE_COLUMNS, ImportProblem, import_materials
from materials.models import Material

LIST = "admin:materials_material_changelist"
IMPORT = "admin:materials_material_import"


def row(code, **values):
    base = {"code": code, "name": "خامة تجربة", "group": "ألواح / Boards", "unit": "لوح",
            "unit_source": "مفترضة / assumed", "stock": 5, "usage": "نشط / Active"}
    return {**base, **values}


def workbook(*rows, sheet="Materials", estimated=False):
    book = Workbook()
    ws = book.active
    ws.title = sheet
    columns = {**COLUMNS, **ESTIMATE_COLUMNS} if estimated else COLUMNS
    ws.append([f"عربي\n{title}" for title in columns.values()])
    for r in rows:
        ws.append([r.get(key) for key in columns])
    out = BytesIO()
    book.save(out)
    out.seek(0)
    return out


@override_settings(ESHRAKA_ENV="test")
class MaterialsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_eshraka", stdout=None)
        cls.admin = get_user_model().objects.create_superuser("admin", password="x")

    def user(self, role):
        user = get_user_model().objects.create_user(role, password="x", is_staff=True)
        user.groups.add(Group.objects.get(name=role))
        return user

    def upload(self, book):
        self.client.force_login(self.admin)
        return self.client.post(reverse(IMPORT), {"file": SimpleUploadedFile("list.xlsx", book.read())}, follow=True)

    def test_import_keeps_assumed_units_and_duplicates_marked_and_price_blank(self):
        self.upload(workbook(
            row("T-1", check="card 9 is used by 2 items; possible duplicate of T-2; negative stock"),
            row("T-2", unit="كيلو", unit_source="من الملف / in file", price=12.5),
            row("T-3", group="قشرة / Veneer (new group)", unit="غير معروف", thickness='3/4"'),
        ))
        one, two, three = Material.objects.order_by("code")
        self.assertTrue(one.unit_assumed)
        self.assertEqual((one.possible_duplicates, one.purchase_price, one.unit.code), ("T-2", None, "SHEET"))
        self.assertEqual(one.usage, "active")
        self.assertFalse(two.unit_assumed)
        self.assertEqual(two.purchase_price, Decimal("12.5"))
        self.assertEqual((three.group.code, three.unit, three.unit_assumed), ("VENEER", None, True))
        self.assertTrue(AuditLog.objects.filter(model="materials.Material", user=self.admin).exists())

    def test_second_import_fills_empty_prices_only(self):
        import_materials(workbook(row("T-1"), row("T-2", price=10)))
        Material.objects.filter(old_code="T-1").update(name_ar="اسم مصحح")
        result = import_materials(workbook(row("T-1", price=7), row("T-2", price=99), row("T-3")))
        self.assertEqual((result.created, result.prices_filled, result.unchanged), (1, 1, 1))
        one = Material.objects.get(old_code="T-1")
        self.assertEqual((one.name_ar, one.purchase_price), ("اسم مصحح", 7))
        self.assertEqual(Material.objects.get(old_code="T-2").purchase_price, 10)

    def test_unreadable_or_negative_price_is_reported_and_left_blank(self):
        result = import_materials(workbook(row("T-1", price="غالي"), row("T-2", price=-1), row("T-3", price="NaN")))
        self.assertEqual(result.bad_prices, ["T-1", "T-2", "T-3"])
        self.assertFalse(Material.objects.filter(purchase_price__isnull=False).exists())

    def test_wrong_files_save_nothing(self):
        for file in (BytesIO(b"hello"), workbook(row("A"), sheet="Other"), workbook(), workbook(row("A"), row("A")),
                     workbook(row("A"), row("B", group="x / Unknown"))):
            with self.assertRaises(ImportProblem):
                import_materials(file)
        self.assertFalse(Material.objects.exists())
        self.assertContains(self.upload(BytesIO(b"hello")), "errorlist")

    @override_settings(ESHRAKA_ENV="live")
    def test_import_is_refused_on_live(self):
        with self.assertRaises(PermissionDenied):
            import_materials(workbook(row("T-1")))
        self.assertEqual(self.upload(workbook(row("T-1"))).status_code, 403)
        self.assertNotContains(self.client.get(reverse(LIST)), reverse(IMPORT))
        self.assertFalse(Material.objects.exists())

    def test_storekeeper_edits_materials_without_seeing_prices(self):
        m = Material.objects.create(code="T-1", name_ar="خامة", group=ItemGroup.objects.get(code="BOARDS"),
                                    purchase_price=Decimal("4321"), price_estimated=True, price_basis="Secret 4321")
        self.client.force_login(self.user("storekeeper"))
        change = reverse("admin:materials_material_change", args=[m.pk])
        for url in (reverse(LIST), change):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, "4321")
            self.assertNotContains(response, "4,321")
            self.assertNotContains(response, "purchase_price")
            self.assertNotContains(response, "Secret")
            self.assertNotContains(response, "field-price")
        self.client.post(change, {"kind": "material", "code": "T-1", "name_ar": "خامة مصححة", "group": m.group_id, "active": "on",
                                  "purchase_price": "1", "purchase_factor": "1"})
        m.refresh_from_db()
        self.assertEqual((m.name_ar, m.purchase_price), ("خامة مصححة", 4321))
        self.assertEqual(self.client.get(reverse(IMPORT)).status_code, 403)

    def test_whole_quantities_are_not_shown_with_a_decimal_comma(self):
        import_materials(workbook(row("T-1", stock=18, price=12.5)))
        self.client.force_login(self.admin)
        response = self.client.get(reverse(LIST))
        self.assertContains(response, '<td class="field-old_stock">18</td>')
        self.assertContains(response, '<td class="field-price">12.5</td>')

    def test_estimates_stay_marked_until_a_real_price_replaces_them(self):
        import_materials(workbook(row("T-1"), row("T-2", price=50), row("T-3"), row("T-5")))
        guess = {"confidence": "Low", "basis": "Shop average"}
        rows = [row(f"T-{n}", price=9, **guess) for n in range(1, 5)] + [row("T-5", **guess)]
        result = import_materials(workbook(*rows, estimated=True))
        self.assertEqual((result.created, result.prices_filled, result.unchanged), (1, 2, 2))
        state = lambda code: Material.objects.values_list("purchase_price", "price_estimated", "price_basis").get(old_code=code)
        self.assertEqual(state("T-1"), (9, True, "Low: Shop average"))
        self.assertEqual(state("T-2"), (50, False, ""))          # a real price is never replaced by an estimate
        self.assertEqual(state("T-4"), (9, True, "Low: Shop average"))
        self.assertEqual(state("T-5"), (None, False, ""))
        self.client.force_login(self.admin)
        self.assertEqual([m.old_code for m in self.client.get(reverse(LIST), {"price": "estimated"}).context["cl"].queryset],
                         ["T-1", "T-3", "T-4"])
        # The real file wins, even when the real price equals the estimate; an empty cell changes nothing.
        import_materials(workbook(row("T-1", price=12), row("T-3", price=9), row("T-4")))
        self.assertEqual(state("T-1"), (12, False, ""))
        self.assertEqual(state("T-3"), (9, False, ""))
        self.assertTrue(state("T-4")[1])
        # So does a price typed on the card.
        m = Material.objects.get(old_code="T-4")
        url = reverse("admin:materials_material_change", args=[m.pk])
        self.assertContains(self.client.get(url), "Shop average")
        data = {"old_code": m.old_code, "name_ar": m.name_ar, "kind": m.kind, "group": m.group_id, "active": "on",
                "purchase_factor": "1"}
        self.client.post(url, {**data, "purchase_price": "9.0000"})
        self.assertTrue(state("T-4")[1])
        self.client.post(url, {**data, "purchase_price": "15"})
        self.assertEqual(state("T-4"), (15, False, ""))

    def test_estimates_cannot_be_saved_on_live(self):
        m = Material(code="T-1", name_ar="خامة", group=ItemGroup.objects.get(code="BOARDS"), purchase_price=1,
                     price_estimated=True)
        with override_settings(ESHRAKA_ENV="live"), self.assertRaises(ValidationError):
            m.save()
        self.assertFalse(Material.objects.exists())

    def test_price_filter_and_actions(self):
        import_materials(workbook(row("T-1"), row("T-2", price=3)))
        self.client.force_login(self.admin)
        response = self.client.get(reverse(LIST), {"price": "missing"})
        self.assertEqual([m.old_code for m in response.context["cl"].queryset], ["T-1"])
        ids = list(Material.objects.values_list("pk", flat=True))
        for action in ("mark_checked", "confirm_unit"):
            self.client.post(reverse(LIST), {"action": action, "_selected_action": ids})
        self.assertEqual(Material.objects.filter(reviewed=True, unit_assumed=False).count(), 2)
