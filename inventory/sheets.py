"""Fill long documents from Excel: opening stock and count sheets. Nothing is
saved unless every row in the file is right."""

from decimal import Decimal, InvalidOperation
from io import BytesIO
from zipfile import BadZipFile

from django.db import transaction
from django.utils.translation import get_language_bidi
from django.utils.translation import gettext as _
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils.exceptions import InvalidFileException

from core.documents import Status
from core.workflow import WorkflowError
from materials.models import Material

from .models import CountLine, StockLine

MAX_ROWS = 10000
MAX_BYTES = 5 * 1024 * 1024
LIMIT = Decimal("1000000000")


def blank_sheet(rows, with_cost):
    """rows: (item, quantity or None, cost or None)."""
    book = Workbook()
    sheet = book.active
    sheet.sheet_view.rightToLeft = get_language_bidi()
    sheet.append(["Code / الكود", "Item / الصنف", "Unit / الوحدة", "Quantity / الكمية"]
                 + (["Cost / التكلفة"] if with_cost else []) + ["Old code / الكود القديم"])
    for item, quantity, cost in rows:
        name = item.name_ar
        sheet.append([item.code, "'" + name if name[:1] in "=+-@" else name, item.unit.name_ar if item.unit else "", quantity]
                     + ([cost] if with_cost else []) + [item.old_code])
    for column, width in zip("ABCDEF", (16, 55, 14, 14, 14, 14)):
        sheet.column_dimensions[column].width = width
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    sheet.freeze_panes = "A2"
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def _number(value):
    if value is None or str(value).strip() == "":
        return None
    try:
        number = Decimal(str(value).strip().replace(",", ""))
    except InvalidOperation:
        raise ValueError from None
    if not number.is_finite() or not 0 <= number < LIMIT:
        raise ValueError
    return number.quantize(Decimal("0.0001"))


def read_sheet(file):
    """Returns [(item, quantity, cost)] for the rows that have a quantity."""
    if file.size > MAX_BYTES:
        raise WorkflowError(_("The file is too large."))
    try:
        book = load_workbook(file, read_only=True, data_only=True)
    except (InvalidFileException, BadZipFile, KeyError, ValueError, OSError):
        raise WorkflowError(_("This is not an Excel (.xlsx) file.")) from None
    rows = book.active.iter_rows(values_only=True)
    head = [str(h or "").split(" / ")[0].strip().lower() for h in next(rows, [])]
    if "code" not in head or "quantity" not in head:
        raise WorkflowError(_("The file needs the columns Code and Quantity. Download the sheet from this screen first."))
    at = {name: head.index(name) for name in ("code", "quantity", "cost") if name in head}
    active = list(Material.objects.filter(active=True))
    items = {m.old_code: m for m in active if m.old_code}   # files made before the number ranges still work
    items.update({m.code: m for m in active})
    result, seen, problems = [], set(), []
    for number, row in enumerate(rows, 2):
        if number > MAX_ROWS:
            raise WorkflowError(_("The file is too large."))
        code = str(row[at["code"]] or "").strip() if at["code"] < len(row) else ""
        if not code:
            continue
        try:
            quantity = _number(row[at["quantity"]])
            cost = _number(row[at["cost"]]) if "cost" in at else None
        except ValueError:
            problems.append(_("row %(row)d: the number cannot be read") % {"row": number})
            continue
        if quantity is None:
            continue
        if code not in items:
            problems.append(_("row %(row)d: unknown code %(code)s") % {"row": number, "code": code[:40]})
        elif items[code].pk in seen:
            problems.append(_("row %(row)d: %(code)s is repeated") % {"row": number, "code": code})
        else:
            result.append((items[code], quantity, cost))
            seen.add(items[code].pk)
    if problems:
        raise WorkflowError(_("Nothing was loaded. %(problems)s") % {"problems": "; ".join(problems[:10])})
    if not result:
        raise WorkflowError(_("The file has no quantities."))
    return result


def _lock_draft(doc):
    fresh = type(doc)._base_manager.select_for_update().get(pk=doc.pk)
    if fresh.status != Status.DRAFT:
        raise WorkflowError(_("%(doc)s is no longer a draft, so it cannot be changed.") % {"doc": doc.number})


@transaction.atomic
def load_opening(doc, file, may_price):
    rows = read_sheet(file)
    _lock_draft(doc)
    doc.lines.all().delete()
    StockLine.objects.bulk_create([
        StockLine(document=doc, item=item, quantity=quantity, unit_cost=cost if may_price else None)
        for item, quantity, cost in rows if quantity > 0])
    return doc.lines.count()


@transaction.atomic
def load_count(doc, file):
    """Counted quantities for items already on the sheet; the system quantity stays as prepared."""
    rows = read_sheet(file)
    _lock_draft(doc)
    lines = {line.item_id: line for line in doc.lines.all()}
    unknown = [item.code for item, _q, _c in rows if item.pk not in lines]
    if unknown:
        raise WorkflowError(_("Nothing was loaded. These items are not on this count sheet: %(codes)s") % {
            "codes": ", ".join(unknown[:10])})
    changed = []
    for item, quantity, _cost in rows:
        lines[item.pk].counted = quantity
        changed.append(lines[item.pk])
    CountLine.objects.bulk_update(changed, ["counted"])
    return len(changed)
