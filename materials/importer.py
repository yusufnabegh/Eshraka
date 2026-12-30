"""Load the draft materials list (Excel) into the Test system.

Safe to run again with the same file: new codes are added and empty prices are
filled, but nothing a person has already entered is overwritten.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from openpyxl import load_workbook

from core.models import ItemGroup, UnitOfMeasure

from .models import Material

SHEET = "Materials"
MAX_ROWS = 20000
# Headers in the file are bilingual, Arabic then English; the English line is matched.
COLUMNS = {
    "code": "Proposed code", "name": "Item name", "group": "Group", "type": "Type", "thickness": "Thickness",
    "width": "Width", "length": "Length", "color": "Colour code", "unit": "Unit", "unit_source": "Unit source",
    "stock": "Dec stock", "usage": "Status", "client": "Client in name", "price": "Purchase price, EGP",
    "check": "To check", "source": "Source sheet, row", "original": "Original name",
}
UNIT_ALIASES = {"فرخ": "SHEET", "زجاجة": "BOTTLE", "كيس": "BAG"}
USAGE = {
    "Active": Material.Usage.ACTIVE,
    "In stock, not used in 2026": Material.Usage.IDLE,
    "Count needed": Material.Usage.COUNT,
    "No stock, not used in 2026": Material.Usage.NONE,
}


class ImportProblem(Exception):
    """The file cannot be used. Nothing was saved."""


@dataclass
class Result:
    created: int = 0
    prices_filled: int = 0
    unchanged: int = 0
    bad_prices: list = field(default_factory=list)


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _english(value):
    return _text(value).split(" / ")[-1].strip()


def _decimal(value, places):
    if _text(value) == "":
        return None
    try:
        number = Decimal(_text(value).replace(",", ""))
        if not number.is_finite():
            raise ValueError(value)
        return number.quantize(Decimal(1).scaleb(-places))
    except InvalidOperation as exc:
        raise ValueError(value) from exc


def _read(file):
    try:
        book = load_workbook(file, read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises many kinds for a file that is not a workbook
        raise ImportProblem("not_excel") from exc
    if SHEET not in book.sheetnames:
        raise ImportProblem("wrong_layout")
    rows = book[SHEET].iter_rows(values_only=True)
    headers = [_text(h).split("\n")[-1].strip() for h in next(rows, ())]
    if any(title not in headers for title in COLUMNS.values()):
        raise ImportProblem("wrong_layout")
    where = {key: headers.index(title) for key, title in COLUMNS.items()}
    records = []
    for number, row in enumerate(rows, start=2):
        if number > MAX_ROWS:
            raise ImportProblem("too_long")
        record = {key: row[i] if i < len(row) else None for key, i in where.items()}
        if _text(record["code"]):
            records.append(record)
    if not records:
        raise ImportProblem("empty")
    codes = [_text(r["code"]) for r in records]
    if len(set(codes)) != len(codes):
        raise ImportProblem("repeated_codes")
    return records


@transaction.atomic
def import_materials(file):
    if settings.ESHRAKA_ENV != "test":
        raise PermissionDenied("Materials can only be imported into the Test system.")
    records = _read(file)
    groups = {g.name_en: g for g in ItemGroup.objects.all()}
    units = {u.name_ar: u for u in UnitOfMeasure.objects.all()}
    by_code = {u.code: u for u in units.values()}
    units.update({alias: by_code[code] for alias, code in UNIT_ALIASES.items() if code in by_code})
    existing = {m.code: m for m in Material.objects.all()}
    result = Result()
    for r in records:
        code = _text(r["code"])
        try:
            price = _decimal(r["price"], 4)
            if price is not None and not 0 <= price < 10**10:
                raise ValueError(price)
        except ValueError:
            result.bad_prices.append(code)
            price = None
        material = existing.get(code)
        if material:
            if price is not None and material.purchase_price is None:
                material.purchase_price = price
                material.save()
                result.prices_filled += 1
            else:
                result.unchanged += 1
            continue
        group = groups.get(re.sub(r"\s*\(new group\)$", "", _english(r["group"])))
        if group is None:
            raise ImportProblem("unknown_group")
        note = _text(r["check"])
        unit = units.get(_text(r["unit"]))
        duplicates = re.search(r"possible duplicate of ([^;]+)", note)
        try:
            stock = _decimal(r["stock"], 3)
        except ValueError:
            stock = None
        Material.objects.create(
            code=code[:30], name_ar=_text(r["name"])[:200], group=group, material_type=_text(r["type"])[:120],
            unit=unit, unit_assumed=unit is None or "assumed" in _text(r["unit_source"]),
            thickness=_text(r["thickness"])[:30], width=_text(r["width"])[:30], length=_text(r["length"])[:30],
            color_code=_text(r["color"])[:40], client_name=_text(r["client"])[:100], purchase_price=price,
            usage=USAGE.get(_english(r["usage"]), ""), reference_stock=stock,
            possible_duplicates=duplicates.group(1).strip()[:200] if duplicates else "", review_note=note,
            original_name=_text(r["original"])[:250], source=_text(r["source"])[:100],
        )
        result.created += 1
    return result
