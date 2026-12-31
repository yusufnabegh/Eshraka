"""Load Eshraka's starting lists: settings, cost centres, warehouses, units
and item groups. Safe to run again: existing codes are left as they are."""

from django.core.management.base import BaseCommand
from django.db import transaction

from core.numbering import NumberRange, seed_ranges
from core.models import CompanySettings, CostCenter, ItemGroup, UnitOfMeasure, Warehouse

COST_CENTERS = [
    ("CC-SHOW", "المعرض", "Showroom", CostCenter.Kind.SHOWROOM),
    ("CC-FACT", "المصنع", "Factory", CostCenter.Kind.FACTORY),
    ("CC-ADMIN", "الإدارة", "Administration", CostCenter.Kind.ADMIN),
]

WAREHOUSES = [
    ("WH-RAW", "مخزن الخامات", "Raw materials", Warehouse.Kind.RAW),
    ("WH-WIP", "إنتاج تحت التشغيل", "Work in progress", Warehouse.Kind.WIP),
    ("WH-FG", "مخزن الإنتاج التام", "Finished goods", Warehouse.Kind.FINISHED),
    ("WH-SHOW", "مخزن المعرض", "Showroom", Warehouse.Kind.SHOWROOM),
    ("WH-SCRAP", "الهالك والبواقي", "Scrap and offcuts", Warehouse.Kind.SCRAP),
]

UNITS = [
    ("SHEET", "لوح", "Sheet"),
    ("M3", "متر مكعب", "Cubic metre"),
    ("BF", "قدم خشب", "Board foot"),
    ("LM", "متر طولي", "Linear metre"),
    ("M2", "متر مربع", "Square metre"),
    ("L", "لتر", "Litre"),
    ("PC", "قطعة", "Piece"),
    ("SET", "طقم", "Set"),
    ("HR", "ساعة", "Hour"),
    ("KG", "كيلو", "Kilogram"),
    ("G", "جرام", "Gram"),
    ("GAL", "جالون", "Gallon"),
    ("ROLL", "لفة", "Roll"),
    ("BOX", "علبة", "Box"),
    ("PACK", "باكو", "Pack"),
    ("BOTTLE", "زجاجة / أنبوبة", "Bottle or tube"),
    ("BAG", "شيكارة", "Bag"),
    ("CARTON", "كرتونة", "Carton"),
    ("JERRYCAN", "جركن", "Jerrycan"),
    ("JAZILA", "جزيلة", "Jazila (paint container)"),
    ("PAIL", "بستلة", "Pail"),
    ("CAN", "عبوة", "Can"),
    ("BARREL", "برميل", "Barrel"),
    ("BUCKET", "جردل", "Bucket"),
]

ITEM_GROUPS = [
    ("RAW-WOOD", "خشب طبيعي", "Raw wood"),
    ("BOARDS", "ألواح", "Boards"),
    ("VENEER", "قشرة", "Veneer"),
    ("HARDWARE", "إكسسوارات ومفصلات", "Hardware and accessories"),
    ("FINISH", "دهانات وتشطيبات", "Paints and finishes"),
    ("UPHOL", "تنجيد وأقمشة", "Upholstery and fabric"),
    ("FG-OFFICE", "أثاث مكتبي", "Finished furniture: Office"),
    ("FG-HOME", "أثاث منزلي", "Finished furniture: Home"),
    ("SERVICES", "خدمات (تصميم، تركيب)", "Services (design, installation)"),
]


class Command(BaseCommand):
    help = "Load Eshraka's starting settings and lists."

    @transaction.atomic
    def handle(self, *args, **options):
        CompanySettings.load()
        for model, rows in ((CostCenter, COST_CENTERS), (Warehouse, WAREHOUSES)):
            for code, ar, en, kind in rows:
                model.objects.get_or_create(code=code, defaults={"name_ar": ar, "name_en": en, "kind": kind})
        for model, rows in ((UnitOfMeasure, UNITS), (ItemGroup, ITEM_GROUPS)):
            for code, ar, en in rows:
                model.objects.get_or_create(code=code, defaults={"name_ar": ar, "name_en": en})
        seed_ranges(NumberRange, ItemGroup)
        self.stdout.write(self.style.SUCCESS("Starting lists loaded."))
