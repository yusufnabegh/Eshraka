"""Reports: each module registers its own. All of them share one screen, with
filters at the top and a button that downloads the same rows as Excel."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

QTY, MONEY, PERCENT, TEXT, DAY = "qty", "money", "percent", "text", "day"


@dataclass(frozen=True)
class Col:
    label: object
    kind: str = TEXT
    total: bool = False


@dataclass(frozen=True)
class Report:
    key: str
    title: object
    group: object
    perm: str
    module: str
    columns: object          # list of Col, or func(request) -> list
    rows: object             # func(request, filters) -> list of tuples; a tuple may end with {"url":, "level":}
    filters: dict = field(default_factory=dict)   # name -> form field factory
    help: object = ""


_REPORTS = {}


def register(*reports):
    for report in reports:
        _REPORTS[report.key] = report


def visible_to(user):
    from features.registry import is_enabled

    on = {code: is_enabled(code) for code in {r.module for r in _REPORTS.values()} if code}   # asked once per module
    return [r for r in _REPORTS.values() if user.has_perm(r.perm) and on.get(r.module, True)]


def month_start():
    return timezone.localdate().replace(day=1)


def from_date(label=_("From"), initial=month_start):
    return lambda: forms.DateField(label=label, required=False, initial=initial,
                                   widget=forms.DateInput(attrs={"type": "date"}))


def to_date(label=_("To"), initial=timezone.localdate):
    return from_date(label, initial)


def choose(label, queryset):
    return lambda: forms.ModelChoiceField(queryset=queryset(), label=label, required=False)


def text(label):
    return lambda: forms.CharField(label=label, required=False)


def show(value, kind):
    from .document_admin import plain, quantity

    if value is None or value == "":
        return ""
    if kind == QTY:
        return quantity(value)
    if kind == MONEY:
        return plain(value)
    if kind == PERCENT:
        return f"{value:.1f}%"
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    return str(value)


def _run(request, report):
    form_class = type("ReportFilters", (forms.Form,), {name: make() for name, make in report.filters.items()})
    start = {}
    for name, f in form_class().fields.items():
        start[name] = f.initial() if callable(f.initial) else f.initial
    form = form_class({**{k: v for k, v in start.items() if v is not None}, **request.GET.dict()})
    filters = form.cleaned_data if form.is_valid() else start
    columns = report.columns(request) if callable(report.columns) else report.columns
    rows = []
    for row in report.rows(request, filters):
        extra = row[-1] if row and isinstance(row[-1], dict) else {}
        rows.append((row[:-1] if extra or (row and isinstance(row[-1], dict)) else row, extra))
    totals = None
    if rows and any(c.total for c in columns):
        totals = [sum((r[0][i] or 0 for r in rows), Decimal(0)) if c.total else "" for i, c in enumerate(columns)]
    return form, columns, rows, totals


def index_view(request):
    groups = {}
    for report in visible_to(request.user):
        groups.setdefault(str(report.group), []).append(report)
    return render(request, "admin/reports_index.html",
                  {**admin.site.each_context(request), "title": _("Reports"), "groups": groups.items()})


def report_view(request, key):
    report = _REPORTS.get(key)
    if report is None:
        raise Http404
    if report not in visible_to(request.user):
        raise PermissionDenied
    form, columns, rows, totals = _run(request, report)
    if request.GET.get("format") == "xlsx":
        return _excel(report, columns, rows, totals)
    query = request.GET.copy()
    query["format"] = "xlsx"
    shown = [{"cells": [(show(v, c.kind), c.kind) for v, c in zip(cells, columns)], **extra} for cells, extra in rows]
    return render(request, "admin/report.html", {
        **admin.site.each_context(request), "title": report.title, "report": report, "form": form,
        "columns": columns, "rows": shown, "excel_url": "?" + query.urlencode(),
        "totals": [show(v, c.kind) for v, c in zip(totals, columns)] if totals else None})


def _excel(report, columns, rows, totals):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    def cell(value):
        if value is None or isinstance(value, (int, float, Decimal, date)):
            return value
        value = str(value)
        # Text that looks like a formula is stored as text, never run by Excel.
        return "'" + value if value[:1] in "=+-@" else value

    book = Workbook()
    sheet = book.active
    sheet.title = "Report"
    from django.utils.translation import get_language_bidi

    sheet.sheet_view.rightToLeft = get_language_bidi()
    sheet.append([str(c.label) for c in columns])
    for cells, _extra in rows:
        sheet.append([cell(v) for v in cells])
    if totals:
        sheet.append([cell(v) for v in totals])
    for i, column in enumerate(columns, 1):
        sheet.column_dimensions[get_column_letter(i)].width = 34 if i <= 2 else 16
        sheet.cell(1, i).font = Font(bold=True)
        if column.kind in (MONEY, QTY):
            for r in range(2, sheet.max_row + 1):
                sheet.cell(r, i).number_format = "#,##0.00" if column.kind == MONEY else "#,##0.####"
    sheet.freeze_panes = "A2"
    out = BytesIO()
    book.save(out)
    response = HttpResponse(out.getvalue(),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{report.key}-{timezone.localdate()}.xlsx"'
    return response


urls = [
    path("admin/reports/", admin.site.admin_view(index_view), name="reports"),
    path("admin/reports/<slug:key>/", admin.site.admin_view(report_view), name="report"),
]
