from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import path, reverse
from django.utils.translation import gettext_lazy as _

from core.documents import Status
from core.document_admin import DocumentAdmin, HidesCosts, LinesInline, plain, quantity
from features.registry import ModuleGatedAdmin, is_enabled
from materials.models import Material

from . import services, sheets
from .models import (CostCorrection, CountLine, GoodsReceipt, MaterialIssue, MaterialReturn, OffcutReturn, OpeningStock,
                     ScrapNote, StockBalance, StockCount, StockLine, StockTransfer)


@admin.register(StockBalance)
class StockBalanceAdmin(HidesCosts, ModuleGatedAdmin, admin.ModelAdmin):
    module_code = "inventory"
    cost_fields = ("average", "stock_value")
    list_display = ("item", "warehouse", "on_hand", "unit", "average", "stock_value")
    list_filter = ("warehouse", "item__kind", "item__group")
    list_select_related = ("item__unit", "warehouse")
    search_fields = ("item__code", "item__old_code", "item__name_ar", "item__name_en")
    list_display_links = None
    fields = readonly_fields = list_display

    def get_list_display(self, request):
        return self.without_costs(request, self.list_display)

    def get_fields(self, request, obj=None):
        """No list links here, but the address can still be typed."""
        return self.without_costs(request, self.fields)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(quantity__gt=0)

    @admin.display(description=_("quantity"), ordering="quantity")
    def on_hand(self, obj):
        return quantity(obj.quantity)

    @admin.display(description=_("unit"))
    def unit(self, obj):
        return obj.item.unit

    @admin.display(description=_("average cost"))
    def average(self, obj):
        return plain(obj.average_cost)

    @admin.display(description=_("value"), ordering="value")
    def stock_value(self, obj):
        return plain(obj.value)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class StockLinesInline(LinesInline):
    model = StockLine
    autocomplete_fields = ("item",)
    readonly_fields = ("line_value", "unit", "quantity_shown")
    cost_fields = ("unit_cost", "line_value")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("item__unit", "document__cost_center", "document__warehouse")

    @admin.display(description=_("value"))
    def line_value(self, obj):
        if not obj or not obj.pk:
            return ""
        if obj.document.status == Status.SUBMITTED:
            return "≈ " + plain(services.estimate(obj))
        return plain(obj.value)

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        if self._editable(request, obj):
            return fields
        return tuple({"quantity": "quantity_shown"}.get(f, f) for f in fields)   # 1.5, not 1.5000

    @admin.display(description=_("quantity"))
    def quantity_shown(self, obj):
        return quantity(obj.quantity)

    @admin.display(description=_("unit"))
    def unit(self, obj):
        return obj.item.unit if obj and obj.item_id and obj.item.unit else ""


class PlainLines(StockLinesInline):
    fields = ("item", "quantity", "unit", "line_value")


class PricedLines(StockLinesInline):
    """The person who prices the document cannot also change the quantities
    that someone else counted."""

    fields = ("item", "quantity", "unit", "unit_cost", "line_value")

    def _own(self, request, obj):
        return obj is None or obj.created_by_id == request.user.pk

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields + (() if self._own(request, obj) else ("item", "quantity"))

    def has_add_permission(self, request, obj=None):
        return self._own(request, obj) and super().has_add_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self._own(request, obj) and super().has_delete_permission(request, obj)


class OffcutLines(StockLinesInline):
    fields = ("item", "quantity", "unit", "piece_size", "grade", "line_value")


class ScrapLines(StockLinesInline):
    fields = ("item", "quantity", "unit", "scrap_reason", "line_value")


class CorrectionLines(StockLinesInline):
    fields = ("item", "unit_cost", "line_value")


class SheetForm(forms.Form):
    file = forms.FileField(label=_("Excel file"), widget=forms.ClearableFileInput(attrs={"accept": ".xlsx"}))


class SheetMixin:
    """Adds 'Fill from Excel' to a document screen."""

    def get_urls(self):
        name = f"{self.opts.app_label}_{self.opts.model_name}_sheet"
        return [path("<int:pk>/sheet/", self.admin_site.admin_view(self.sheet_view), name=name), *super().get_urls()]

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        context = dict(extra_context or {})
        obj = self.get_object(request, object_id) if object_id else None
        if obj and self.may_fill(request, obj):
            context["sheet_url"] = reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_sheet", args=[obj.pk])
        return super().changeform_view(request, object_id, form_url, context)

    def may_fill(self, request, obj):
        return self.has_change_permission(request, obj) and obj.created_by_id == request.user.pk

    def sheet_view(self, request, pk):
        obj = get_object_or_404(self.get_queryset(request), pk=pk)
        if not self.may_fill(request, obj):
            raise PermissionDenied
        if request.GET.get("download"):
            response = HttpResponse(self.make_sheet(request, obj), content_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
            response["Content-Disposition"] = f'attachment; filename="{obj.number}.xlsx"'
            return response
        form = SheetForm(request.POST or None, request.FILES or None)
        if request.method == "POST" and form.is_valid():
            try:
                count = self.load_sheet(request, obj, form.cleaned_data["file"])
            except ValidationError as exc:
                form.add_error("file", exc)
            else:
                self.message_user(request, _("%(n)d lines loaded from the file.") % {"n": count}, messages.SUCCESS)
                return self.to_document(obj)
        return render(request, "admin/inventory/sheet.html", {
            **self.admin_site.each_context(request), "opts": self.opts, "form": form, "document": obj,
            "title": _("Fill from Excel")})


class DefaultWarehouse:
    """New documents start with the usual warehouse already chosen."""

    default_warehouse = "raw"

    def get_changeform_initial_data(self, request):
        from core.models import Warehouse

        first = Warehouse.objects.filter(kind=self.default_warehouse, active=True).first()
        return {**({"warehouse": first.pk} if first else {}), **super().get_changeform_initial_data(request)}


class StoreAdmin(DefaultWarehouse, DocumentAdmin):
    autocomplete_fields = ("cost_center",)
    cost_fields = ("value_shown",)
    readonly_fields = ("value_shown",)
    list_select_related = ("cost_center", "warehouse", "created_by")

    @admin.display(description=_("total value"), ordering="total_value")
    def value_shown(self, obj):
        if obj.status == Status.SUBMITTED:
            return "≈ " + plain(sum(services.estimate(line) for line in obj.lines.select_related("item", "document")))
        return plain(obj.total_value) if obj.status in (Status.POSTED, Status.REVERSED) else ""

    def get_form(self, request, obj=None, change=False, **kwargs):
        """These are required on this screen even though the table allows blanks."""
        form = super().get_form(request, obj, change, **kwargs)
        for name in ("warehouse", "to_warehouse", "cost_center"):
            if name in form.base_fields:
                form.base_fields[name].required = True
        return form


@admin.register(OpeningStock)
class OpeningStockAdmin(SheetMixin, StoreAdmin):
    form_fields = ("date", "warehouse", "notes")
    result_fields = ("value_shown",)
    list_display = ("number", "date", "warehouse", "status", "value_shown", "created_by")
    inlines = [PricedLines]

    def make_sheet(self, request, obj):
        on_sheet = {line.item_id: line for line in obj.lines.all()}
        rows = []
        for item in Material.objects.filter(active=True).select_related("unit").order_by("code"):
            line = on_sheet.get(item.pk)
            cost = line.unit_cost if line and line.unit_cost is not None else item.purchase_price
            rows.append((item, line.quantity if line else None, cost))
        return sheets.blank_sheet(rows, with_cost=self.sees_costs(request))

    def load_sheet(self, request, obj, file):
        return sheets.load_opening(obj, file, may_price=self.sees_costs(request))


@admin.register(GoodsReceipt)
class GoodsReceiptAdmin(StoreAdmin):
    form_fields = ("date", "warehouse", "party", "paper_number", "notes")
    result_fields = ("value_shown",)
    list_display = ("number", "date", "party", "paper_number", "warehouse", "status", "value_shown")
    search_fields = ("number", "party", "paper_number", "notes")
    inlines = [PricedLines]

    def has_add_permission(self, request):
        """Once purchasing is on, goods are received against a purchase order."""
        return not is_enabled("purchasing") and super().has_add_permission(request)


@admin.register(MaterialIssue)
class MaterialIssueAdmin(StoreAdmin):
    form_fields = ("date", "warehouse", "cost_center", "notes")
    result_fields = ("value_shown",)
    list_display = ("number", "date", "cost_center", "warehouse", "status", "value_shown", "created_by")
    search_fields = ("number", "cost_center__code", "cost_center__name_ar", "notes")
    inlines = [PlainLines]


@admin.register(MaterialReturn)
class MaterialReturnAdmin(StoreAdmin):
    form_fields = ("date", "cost_center", "warehouse", "notes")
    result_fields = ("value_shown",)
    list_display = ("number", "date", "cost_center", "warehouse", "status", "value_shown", "created_by")
    inlines = [PlainLines]


@admin.register(OffcutReturn)
class OffcutReturnAdmin(StoreAdmin):
    default_warehouse = "scrap"
    form_fields = ("date", "cost_center", "warehouse", "notes")
    result_fields = ("value_shown",)
    list_display = ("number", "date", "cost_center", "status", "value_shown", "created_by")
    inlines = [OffcutLines]


@admin.register(ScrapNote)
class ScrapNoteAdmin(StoreAdmin):
    form_fields = ("date", "cost_center", "notes")
    result_fields = ("value_shown",)
    list_display = ("number", "date", "cost_center", "status", "value_shown", "created_by")
    inlines = [ScrapLines]


@admin.register(StockTransfer)
class StockTransferAdmin(StoreAdmin):
    form_fields = ("date", "warehouse", "to_warehouse", "reason", "notes")
    result_fields = ("value_shown",)
    list_display = ("number", "date", "warehouse", "to_warehouse", "reason", "status", "value_shown")
    inlines = [PlainLines]


@admin.register(CostCorrection)
class CostCorrectionAdmin(StoreAdmin):
    form_fields = ("date", "warehouse", "reason", "is_opening_price", "notes")
    result_fields = ("value_shown",)
    list_display = ("number", "date", "warehouse", "reason", "status", "value_shown", "created_by")
    inlines = [CorrectionLines]


class CountLinesInline(LinesInline):
    """A blind count: while people are counting, the sheet does not show what
    the system expects."""

    model = CountLine
    extra = 0
    autocomplete_fields = ("item",)
    readonly_fields = ("unit", "book", "diff", "diff_value")
    cost_fields = ("diff_value",)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("item__unit")

    def get_fields(self, request, obj=None):
        if obj is None or obj.is_draft:
            return ("item", "unit", "counted", "comment")
        return self.without_costs(request, ("item", "unit", "book", "counted", "diff", "diff_value", "comment"))

    @admin.display(description=_("unit"))
    def unit(self, obj):
        return obj.item.unit if obj and obj.item_id and obj.item.unit else ""

    @admin.display(description=_("quantity in the system"))
    def book(self, obj):
        return quantity(obj.book_quantity)

    @admin.display(description=_("difference"))
    def diff(self, obj):
        return quantity(obj.difference)

    @admin.display(description=_("difference value"))
    def diff_value(self, obj):
        return plain(obj.difference_value)


@admin.register(StockCount)
class StockCountAdmin(DefaultWarehouse, SheetMixin, DocumentAdmin):
    form_fields = ("date", "warehouse", "scope", "top_items", "notes")
    result_fields = ("value_shown",)
    cost_fields = ("value_shown",)
    readonly_fields = ("value_shown",)
    list_display = ("number", "date", "warehouse", "scope", "status", "value_shown", "created_by")
    inlines = [CountLinesInline]

    @admin.display(description=_("net difference value"))
    def value_shown(self, obj):
        return plain(obj.difference_value)

    def may_fill(self, request, obj):
        return self.has_change_permission(request, obj) and obj.lines.exists()

    def make_sheet(self, request, obj):
        lines = obj.lines.select_related("item__unit").order_by("item__code")
        return sheets.blank_sheet([(line.item, line.counted, None) for line in lines], with_cost=False)

    def load_sheet(self, request, obj, file):
        return sheets.load_count(obj, file)
