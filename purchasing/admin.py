from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html_join
from django.utils.translation import gettext_lazy as _

from core.admin import NamedAdmin
from core.document_admin import DocumentAdmin, LinesInline, plain, quantity
from core.documents import Status
from features.registry import ModuleGatedAdmin

from .files import FilesField, add_files
from .models import (InvoiceFile, InvoiceLine, OrderLine, PaymentLine, PurchaseOrder, PurchaseRequest, Receipt, ReceiptLine,
                     RequestLine, Supplier, SupplierDeposit, SupplierInvoice, SupplierPayment)


@admin.register(Supplier)
class SupplierAdmin(ModuleGatedAdmin, NamedAdmin):
    module_code = "purchasing"
    list_display = ("code", "name_ar", "kind", "phone", "payment_days", "old_code", "approved", "active")
    list_filter = ("kind", "approved", "active")
    search_fields = ("code", "old_code", "name_ar", "name_en", "tax_number", "phone")
    fields = ("code", "kind", "name_ar", "name_en", "tax_number", "phone", "address", "bank_account", "payment_days", "old_code", "notes",
              "active", "approved", "approved_by", "changed_by")
    readonly_fields = ("code", "approved", "approved_by", "changed_by")
    actions = ["approve_selected"]

    def get_fields(self, request, obj=None):
        # Bank details only for people who deal with money.
        sees = request.user.has_perm("inventory.view_stock_value")
        return tuple(f for f in self.fields if sees or f != "bank_account")

    def lookup_allowed(self, lookup, value, request):
        if "bank_account" in lookup and not request.user.has_perm("inventory.view_stock_value"):
            return False
        return super().lookup_allowed(lookup, value, request)

    def save_model(self, request, obj, form, change):
        obj.changed_by = request.user
        super().save_model(request, obj, form, change)

    def has_approve_permission(self, request):
        return request.user.has_perm("purchasing.approve_supplier")

    @admin.action(description=_("Approve the selected suppliers"), permissions=["approve"])
    def approve_selected(self, request, queryset):
        for supplier in queryset.filter(approved=False):
            if supplier.changed_by_id == request.user.pk:
                self.message_user(request, _("%(s)s was last changed by you, so another person must approve it.") % {
                    "s": supplier}, messages.ERROR)
                continue
            supplier.approved, supplier.approved_by = True, request.user
            supplier.save()
            self.message_user(request, _("%(s)s is approved.") % {"s": supplier}, messages.SUCCESS)


class BuyingLines(LinesInline):
    """Shows the purchase unit, and tidy quantities once the document is read-only."""

    readonly_fields = ("unit", "quantity_shown")

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        if self._editable(request, obj):
            return fields
        return tuple("quantity_shown" if f == "quantity" else f for f in fields)

    @staticmethod
    def item_of(obj):
        return obj.order_line.item if hasattr(obj, "order_line_id") else obj.item

    @admin.display(description=_("unit"))
    def unit(self, obj):
        return (self.item_of(obj).buying_unit or "") if obj and obj.pk else ""

    @admin.display(description=_("quantity"))
    def quantity_shown(self, obj):
        return quantity(obj.quantity)


class RequestLines(BuyingLines):
    model = RequestLine
    autocomplete_fields = ("item",)
    fields = ("item", "quantity", "unit", "comment", "price", "ordered_shown")
    readonly_fields = BuyingLines.readonly_fields + ("price", "ordered_shown")
    cost_fields = ("price",)

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        return tuple(f for f in fields if f not in ("price", "ordered_shown")) if self._editable(request, obj) else fields

    @admin.display(description=_("estimated price"))
    def price(self, obj):
        return plain(obj.estimated_price)

    @admin.display(description=_("ordered"))
    def ordered_shown(self, obj):
        return quantity(obj.ordered)


class OrderLines(BuyingLines):
    model = OrderLine
    autocomplete_fields = ("item",)
    fields = ("item", "quantity", "unit", "unit_price", "line_total", "price_reason", "requested", "received", "invoiced")
    readonly_fields = BuyingLines.readonly_fields + ("line_total", "requested", "received", "invoiced")
    cost_fields = ("unit_price", "line_total", "price_reason", "invoiced")

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        hidden = ("received", "invoiced") if self._editable(request, obj) else ()
        return tuple(f for f in fields if f not in hidden)

    @admin.display(description=_("total before VAT"))
    def line_total(self, obj):
        return plain(obj.quantity * obj.unit_price) if obj and obj.pk and obj.unit_price is not None else ""

    @admin.display(description=_("purchase request"))
    def requested(self, obj):
        return obj.request_line.document.number if obj and obj.request_line_id else ""

    @admin.display(description=_("received"))
    def received(self, obj):
        return quantity(obj.received_quantity)

    @admin.display(description=_("invoiced"))
    def invoiced(self, obj):
        return quantity(obj.invoiced_quantity)


class FromOrderLines(BuyingLines):
    """Lines made from the order: people fill them in but do not add others."""

    extra = 0

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description=_("item"))
    def item(self, obj):
        return obj.order_line.item

    @admin.display(description=_("ordered"))
    def ordered(self, obj):
        return quantity(obj.order_line.quantity)


class ReceiptLines(FromOrderLines):
    model = ReceiptLine
    fields = ("item", "unit", "ordered", "quantity", "comment", "worth")
    readonly_fields = BuyingLines.readonly_fields + ("item", "ordered", "worth")
    cost_fields = ("worth",)

    @admin.display(description=_("value"))
    def worth(self, obj):
        return plain(obj.value)


class InvoiceLines(FromOrderLines):
    model = InvoiceLine
    fields = ("item", "unit", "quantity", "unit_price", "agreed", "line_total")
    readonly_fields = BuyingLines.readonly_fields + ("item", "agreed", "line_total")

    @admin.display(description=_("price on the order"))
    def agreed(self, obj):
        return plain(obj.order_line.unit_price)

    @admin.display(description=_("total before VAT"))
    def line_total(self, obj):
        return plain(obj.quantity * obj.unit_price)


class PaymentLines(LinesInline):
    model = PaymentLine
    autocomplete_fields = ("invoice",)
    fields = ("invoice", "supplier_number", "due", "amount")
    readonly_fields = ("supplier_number", "due")

    @admin.display(description=_("supplier's invoice number"))
    def supplier_number(self, obj):
        return obj.invoice.supplier_number if obj and obj.pk else ""

    @admin.display(description=_("due date"))
    def due(self, obj):
        return obj.invoice.due_date.isoformat() if obj and obj.pk else ""


@admin.register(PurchaseRequest)
class PurchaseRequestAdmin(DocumentAdmin):
    form_fields = ("date", "for_stock", "cost_center", "needed_by", "notes")
    result_fields = ("estimate",)
    cost_fields = ("estimate",)
    readonly_fields = ("estimate",)
    autocomplete_fields = ("cost_center",)
    list_display = ("number", "date", "for_stock", "cost_center", "needed_by", "status", "estimate", "created_by")
    list_select_related = ("cost_center", "created_by")
    inlines = [RequestLines]

    @admin.display(description=_("estimated value"), ordering="estimated_total")
    def estimate(self, obj):
        return plain(obj.estimated_total)


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(DocumentAdmin):
    form_fields = ("date", "supplier", "warehouse", "deliver_by", "vat_rate", "deposit_percent", "notes")
    result_fields = ("net", "with_vat", "deposits")
    cost_fields = ("deposit_percent", "net", "with_vat", "deposits")
    readonly_fields = ("net", "with_vat", "deposits")
    autocomplete_fields = ("supplier",)
    list_display = ("number", "date", "supplier", "deliver_by", "status", "net", "created_by")
    list_select_related = ("supplier", "created_by")
    search_fields = ("number", "supplier__name_ar", "supplier__name_en", "supplier__code", "notes")
    inlines = [OrderLines]

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change, **kwargs)
        for name in ("supplier", "warehouse"):
            if name in form.base_fields:
                form.base_fields[name].required = True
        return form

    def get_changeform_initial_data(self, request):
        from core.models import Warehouse

        first = Warehouse.objects.filter(kind=Warehouse.Kind.RAW, active=True).first()
        return {**({"warehouse": first.pk} if first else {}), **super().get_changeform_initial_data(request)}

    @admin.display(description=_("total before VAT"), ordering="net_total")
    def net(self, obj):
        return plain(obj.net_total)

    @admin.display(description=_("total with VAT"))
    def with_vat(self, obj):
        return plain(obj.with_vat)

    @admin.display(description=_("deposits paid"))
    def deposits(self, obj):
        return plain(sum(d.amount - d.returned for d in obj.deposits.filter(status=Status.POSTED)))


class FromOrderAdmin(DocumentAdmin):
    """Made with a button on the purchase order, never from an empty form."""

    def has_add_permission(self, request):
        return False

    @admin.display(description=_("supplier"))
    def supplier_name(self, obj):
        return obj.order.supplier


@admin.register(Receipt)
class ReceiptAdmin(FromOrderAdmin):
    form_fields = ("order", "supplier_name", "date", "delivery_note", "notes")
    result_fields = ("worth",)
    cost_fields = ("worth",)
    readonly_fields = ("order", "supplier_name", "worth")
    list_display = ("number", "date", "order", "supplier_name", "delivery_note", "status", "worth", "created_by")
    list_select_related = ("order__supplier", "created_by")
    search_fields = ("number", "order__number", "order__supplier__name_ar", "delivery_note")
    inlines = [ReceiptLines]

    @admin.display(description=_("total value"), ordering="total_value")
    def worth(self, obj):
        return plain(obj.total_value)


@admin.register(SupplierInvoice)
class SupplierInvoiceAdmin(FromOrderAdmin):
    form_fields = ("order", "supplier", "supplier_number", "date", "due_date", "extra_cost", "vat", "paper_total", "photos",
                   "notes")
    result_fields = ("total", "deposit_used", "paid", "left")
    readonly_fields = ("order", "supplier", "photos", "left")
    list_display = ("number", "date", "supplier", "supplier_number", "due_date", "total", "paid", "status", "has_photo")
    list_filter = ("status", "due_date")
    list_select_related = ("supplier",)
    search_fields = ("number", "supplier_number", "supplier__name_ar", "supplier__code", "order__number")
    inlines = [InvoiceLines]
    change_form_template = "admin/purchasing/invoice_change_form.html"

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change, **kwargs)
        for name in ("paper_total", "supplier_number"):   # checked when posting, so a draft can be saved half done
            if name in form.base_fields:
                form.base_fields[name].required = False
        return form

    def save_model(self, request, obj, form, change):
        if "date" in form.changed_data and "due_date" not in form.changed_data:
            obj.due_date = None   # worked out again from the invoice date and the supplier's days to pay
        super().save_model(request, obj, form, change)

    def get_queryset(self, request):
        from django.db.models import Exists, OuterRef

        return super().get_queryset(request).annotate(
            _photo=Exists(InvoiceFile.objects.filter(invoice=OuterRef("pk"))))

    @admin.display(description=_("photo"), boolean=True)
    def has_photo(self, obj):
        return obj._photo

    @admin.display(description=_("left to pay"))
    def left(self, obj):
        return plain(obj.open_amount)

    @admin.display(description=_("invoice photos"))
    def photos(self, obj):
        if not obj or not obj.pk:
            return "-"
        return format_html_join(" · ", '<a href="{}" target="_blank" rel="noopener">{}</a>', (
            (reverse("admin:purchasing_supplierinvoice_file", args=[obj.pk, f.pk]), f.name)
            for f in obj.files.only("pk", "name"))) or "-"

    def get_urls(self):
        view = self.admin_site.admin_view
        return [path("<int:pk>/file/<int:file_pk>/", view(self.file_view), name="purchasing_supplierinvoice_file"),
                path("<int:pk>/add-file/", view(self.add_file_view), name="purchasing_supplierinvoice_addfile"),
                *super().get_urls()]

    def may_add_file(self, request, obj):
        return request.user.has_perm("purchasing.change_supplierinvoice") and obj.status not in (
            Status.REVERSED, Status.CANCELLED)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        obj = self.get_object(request, object_id) if object_id else None
        context = {"add_file_url": reverse("admin:purchasing_supplierinvoice_addfile", args=[obj.pk])
                   if obj and self.may_add_file(request, obj) else None, **(extra_context or {})}
        return super().changeform_view(request, object_id, form_url, context)

    def add_file_view(self, request, pk):
        obj = get_object_or_404(self.get_queryset(request), pk=pk)
        if not self.has_view_permission(request, obj) or not self.may_add_file(request, obj):
            raise PermissionDenied
        if request.method == "POST":
            for problem in add_files(obj, request.FILES.getlist(FilesField), request.user):
                self.message_user(request, problem, messages.ERROR)
        return self.to_document(obj)

    def file_view(self, request, pk, file_pk):
        obj = get_object_or_404(self.get_queryset(request), pk=pk)
        if not self.has_view_permission(request, obj):
            raise PermissionDenied
        file = get_object_or_404(InvoiceFile, pk=file_pk, invoice=obj)
        response = HttpResponse(bytes(file.content), content_type=file.content_type)
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
        response["Content-Disposition"] = f'inline; filename="{obj.number}-{file.pk}"'
        return response


@admin.register(SupplierPayment)
class SupplierPaymentAdmin(DocumentAdmin):
    form_fields = ("date", "supplier", "method", "reference", "withheld", "notes")
    result_fields = ("total", "leaves")
    readonly_fields = ("leaves",)
    autocomplete_fields = ("supplier",)
    list_display = ("number", "date", "supplier", "method", "reference", "total", "status", "created_by")
    list_filter = ("status", "method", "date")
    list_select_related = ("supplier", "created_by")
    search_fields = ("number", "supplier__name_ar", "supplier__code", "reference")
    inlines = [PaymentLines]

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change, **kwargs)
        if "supplier" in form.base_fields:
            form.base_fields["supplier"].required = True
        return form

    @admin.display(description=_("paid out of the bank or cash"))
    def leaves(self, obj):
        return plain(obj.total - obj.withheld)


@admin.register(SupplierDeposit)
class SupplierDepositAdmin(FromOrderAdmin):
    form_fields = ("order", "supplier_name", "date", "method", "reference", "amount", "notes")
    result_fields = ("used", "returned", "left")
    readonly_fields = ("order", "supplier_name", "left")
    list_display = ("number", "date", "order", "supplier_name", "amount", "left", "status", "created_by")
    list_filter = ("status", "method", "date")
    list_select_related = ("order__supplier", "created_by")
    search_fields = ("number", "order__number", "order__supplier__name_ar", "reference")

    @admin.display(description=_("not used yet"))
    def left(self, obj):
        return plain(obj.open_amount)
