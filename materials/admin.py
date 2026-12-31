from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from .importer import ImportProblem, import_materials
from .models import Material

MAX_UPLOAD = 10 * 1024 * 1024
PROBLEMS = {
    "not_excel": _("This is not an Excel (.xlsx) file."),
    "wrong_layout": _("This file does not have the layout of the draft materials list."),
    "too_long": _("This file has too many rows."),
    "empty": _("This file has no materials."),
    "repeated_codes": _("The same code appears twice in this file."),
    "unknown_group": _("This file has an item group that the system does not know."),
}


def plain(number):
    """18.000 as "18": with an Arabic decimal comma, 18,000 reads as eighteen thousand."""
    return None if number is None else f"{number:f}".rstrip("0").rstrip(".") if number % 1 else f"{number:.0f}"


class ImportForm(forms.Form):
    file = forms.FileField(label=_("Excel file"), widget=forms.ClearableFileInput(attrs={"accept": ".xlsx"}))

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > MAX_UPLOAD:
            raise forms.ValidationError(_("The file is larger than 10 MB."))
        return file


class MissingPriceFilter(admin.SimpleListFilter):
    title = _("purchase price")
    parameter_name = "price"

    def lookups(self, request, model_admin):
        return [("missing", _("Missing")), ("estimated", _("Estimated")), ("entered", _("Entered"))]

    def queryset(self, request, queryset):
        if self.value() == "missing":
            return queryset.filter(purchase_price__isnull=True)
        if self.value() in ("estimated", "entered"):
            return queryset.filter(purchase_price__isnull=False, price_estimated=self.value() == "estimated")
        return queryset


class DuplicateFilter(admin.SimpleListFilter):
    title = _("possible duplicate")
    parameter_name = "duplicate"

    def lookups(self, request, model_admin):
        return [("yes", _("Yes"))]

    def queryset(self, request, queryset):
        return queryset.exclude(possible_duplicates="") if self.value() == "yes" else queryset


@admin.register(Material)
class MaterialAdmin(admin.ModelAdmin):
    change_list_template = "admin/materials/material/change_list.html"
    list_per_page = 50
    search_fields = ("code", "old_code", "name_ar", "name_en", "color_code", "original_name")
    list_select_related = ("group", "unit")
    readonly_fields = ("code", "price_status", "old_stock", "original_name", "source")
    actions = ("mark_checked", "confirm_unit")

    @admin.display(description=_("stock in the old Excel"), ordering="reference_stock")
    def old_stock(self, obj):
        return plain(obj.reference_stock)

    @admin.display(description=_("purchase price (EGP)"), ordering="purchase_price")
    def price(self, obj):
        text = plain(obj.purchase_price)
        return format_html("{} ({})", text, _("estimate")) if text and obj.price_estimated else text

    @admin.display(description=_("price status"))
    def price_status(self, obj):
        if obj.pk is None or obj.purchase_price is None:
            return None
        return format_html("{} {}", _("Estimate for testing."), obj.price_basis) if obj.price_estimated else _("Entered")

    def save_model(self, request, obj, form, change):
        if "purchase_price" in form.changed_data:  # a person typed it, so it is no longer an estimate
            obj.price_estimated, obj.price_basis = False, ""
        super().save_model(request, obj, form, change)

    def sees_price(self, request):
        return request.user.has_perm("materials.view_material_price")

    def lookup_allowed(self, lookup, value, request):
        if {"purchase_price", "price_estimated", "price_basis"}.intersection(lookup.split("__")) and not self.sees_price(request):
            return False
        return super().lookup_allowed(lookup, value, request)

    def can_import(self, request):
        return settings.ESHRAKA_ENV == "test" and request.user.has_perm("materials.import_material")

    def get_list_display(self, request):
        price = ("price",) if self.sees_price(request) else ()
        return ("code", "old_code", "name_ar", "group", "unit", "unit_assumed", "old_stock", *price,
                "possible_duplicates", "reviewed")

    def get_list_filter(self, request):
        price = (MissingPriceFilter,) if self.sees_price(request) else ()
        return ("kind", "group", "usage", "reviewed", "unit_assumed", DuplicateFilter, *price, "active")

    def get_fieldsets(self, request, obj=None):
        price = [(_("Price"), {"fields": ("purchase_price", "price_status")})] if self.sees_price(request) else []
        return [
            (None, {"fields": ("code", "name_ar", "name_en", "kind", "group", "material_type", "old_code", "active")}),
            (_("Unit and size"), {"fields": ("unit", "unit_assumed", "purchase_unit", "purchase_factor", "thickness", "width", "length", "color_code")}),
            (_("Stock"), {"fields": ("reorder_level",)}),
            *price,
            (_("Checking"), {"fields": ("reviewed", "possible_duplicates", "review_note", "client_name", "usage")}),
            (_("From the old Excel"), {"fields": ("old_stock", "original_name", "source")}),
        ]

    @admin.action(description=_("Mark as checked"), permissions=["change"])
    def mark_checked(self, request, queryset):
        self._set(request, queryset, reviewed=True)

    @admin.action(description=_("Confirm the unit"), permissions=["change"])
    def confirm_unit(self, request, queryset):
        self._set(request, queryset.filter(unit__isnull=False), unit_assumed=False)

    def _set(self, request, queryset, **values):
        count = 0
        for material in queryset:  # one by one, so each change reaches the audit log
            for name, value in values.items():
                setattr(material, name, value)
            material.save(update_fields=list(values))
            count += 1
        self.message_user(request, _("%(count)d materials updated.") % {"count": count}, messages.SUCCESS)

    def get_urls(self):
        view = self.admin_site.admin_view(self.import_view)
        return [path("import/", view, name="materials_material_import"), *super().get_urls()]

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {**(extra_context or {}), "can_import": self.can_import(request)})

    def import_view(self, request):
        if not self.can_import(request):
            raise PermissionDenied
        form = ImportForm(request.POST or None, request.FILES or None)
        if request.method == "POST" and form.is_valid():
            try:
                result = import_materials(form.cleaned_data["file"])
            except ImportProblem as problem:
                form.add_error("file", PROBLEMS[str(problem)])
            else:
                self.message_user(request, _("%(new)d materials added, %(prices)d prices filled, %(same)d left as they were.") % {
                    "new": result.created, "prices": result.prices_filled, "same": result.unchanged}, messages.SUCCESS)
                if result.bad_prices:
                    self.message_user(request, _("These prices could not be read: %(codes)s") % {
                        "codes": ", ".join(result.bad_prices[:20])}, messages.WARNING)
                return redirect(reverse("admin:materials_material_changelist"))
        context = {**self.admin_site.each_context(request), "opts": self.model._meta, "form": form,
                   "title": _("Import materials from Excel")}
        return render(request, "admin/materials/material/import.html", context)
