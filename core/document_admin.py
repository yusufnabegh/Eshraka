"""Screens for documents. Every document screen works the same way: fill in the
form, then press one of the workflow buttons at the bottom."""

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.http import HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import path, reverse
from django.utils.translation import gettext_lazy as _

from features.registry import ModuleGatedAdmin

from . import workflow
from .documents import Status


def plain(number, places=2):
    """1,234.50 style, the same in both languages."""
    return "" if number is None else f"{number:,.{places}f}"


def quantity(number):
    if number is None:
        return ""
    text = f"{number:,.4f}".rstrip("0").rstrip(".")
    return text or "0"


# Database columns that hold a cost or a price, on any screen.
COST_COLUMNS = frozenset({"value", "total_value", "difference_value", "unit_cost", "purchase_price", "unit_price",
                          "estimated_price", "estimated_total", "net_total", "extra_cost", "vat", "paper_total", "total",
                          "paid", "withheld", "amount", "deposit_percent", "deposit_used", "used", "returned"})


class HidesCosts:
    """Fields listed in cost_fields are shown only to people who may see costs."""

    cost_fields = ()
    cost_perm = "inventory.view_stock_value"

    def sees_costs(self, request):
        return request.user.has_perm(self.cost_perm)

    def without_costs(self, request, names):
        if self.sees_costs(request):
            return names
        return type(names)(n for n in names if n not in self.cost_fields)

    def lookup_allowed(self, lookup, value, request):
        """A filter typed into the address would let people guess a cost they cannot see."""
        if not self.sees_costs(request) and COST_COLUMNS.intersection(lookup.split("__")):
            return False
        return super().lookup_allowed(lookup, value, request)


class LinesInline(HidesCosts, admin.TabularInline):
    """Lines follow their document: editable while it is a draft, read-only after."""

    extra = 1
    # Longer documents show their lines read-only and are filled from Excel:
    # a screen with a thousand search boxes takes a minute to open.
    MOST_EDITABLE_LINES = 100

    def get_fields(self, request, obj=None):
        return self.without_costs(request, super().get_fields(request, obj))

    def _editable(self, request, obj):
        if obj is None:
            return True
        if not hasattr(obj, "_line_count"):
            obj._line_count = self.model._base_manager.filter(document=obj).count()
        return obj.status == Status.DRAFT and obj._line_count <= self.MOST_EDITABLE_LINES

    def has_view_permission(self, request, obj=None):
        return True

    def has_add_permission(self, request, obj=None):
        return self._editable(request, obj)

    def has_change_permission(self, request, obj=None):
        return self._editable(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self._editable(request, obj)


class DocumentAdmin(HidesCosts, ModuleGatedAdmin, admin.ModelAdmin):
    change_form_template = "admin/document_change_form.html"
    formfield_overrides = {models.TextField: {"widget": forms.Textarea(attrs={"rows": 2, "cols": 60})}}
    date_hierarchy = "date"
    list_per_page = 50
    search_fields = ("number", "notes")
    list_filter = ("status", "date")
    form_fields = ("date", "notes")      # what the person fills in
    result_fields = ()                   # filled in by the system
    stamps = ("number", "status", "approval_note", "created_by", "created_at", "approved_by", "approved_at",
              "posted_by", "posted_at")

    @property
    def module_code(self):
        return self.model.MODULE

    def get_list_display(self, request):
        return self.without_costs(request, super().get_list_display(request))

    def get_fieldsets(self, request, obj=None):
        sets = [(None, {"fields": self.without_costs(request, self.form_fields)})]
        if obj:
            results = self.without_costs(request, self.result_fields)
            if results:
                sets.append((_("Results"), {"fields": results}))
            sets.append((_("Document status"), {"fields": self.stamps, "classes": ("collapse",)}))
        return sets

    def get_readonly_fields(self, request, obj=None):
        return tuple(super().get_readonly_fields(request, obj)) + self.stamps + tuple(self.result_fields)

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.status != Status.DRAFT:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is None or obj.status != Status.DRAFT:
            return False
        return super().has_delete_permission(request, obj)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def is_long(self, obj):
        return bool(obj and obj.is_draft and hasattr(obj, "lines")
                    and obj.lines.count() > LinesInline.MOST_EDITABLE_LINES)

    def get_inline_instances(self, request, obj=None):
        # Lines of a long document come from Excel, so saving the screen leaves them alone.
        if request.method == "POST" and self.is_long(obj):
            return []
        return super().get_inline_instances(request, obj)

    # Workflow buttons ------------------------------------------------------

    def get_urls(self):
        name = f"{self.opts.app_label}_{self.opts.model_name}"
        return [
            path("<int:pk>/do/<slug:key>/", self.admin_site.admin_view(self.step_view), name=f"{name}_step"),
            path("<int:pk>/print/", self.admin_site.admin_view(self.print_view), name=f"{name}_print"),
            *super().get_urls(),
        ]

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        obj = self.get_object(request, object_id) if object_id else None
        editable = self.has_change_permission(request, obj) if obj else self.has_add_permission(request)
        if obj is None:
            in_form, outside = workflow.on_draft(self.model, request.user), []
        else:
            steps = workflow.available(obj, request.user)
            in_form = [s for s in steps if editable and not s.needs_reason]
            outside = [s for s in steps if s not in in_form]
        context = {"form_steps": [s for s in in_form if not s.needs_reason], "other_steps": outside,
                   "document": obj, "long_document": self.is_long(obj),
                   "show_save_and_add_another": False,
                   "print_url": reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_print", args=[obj.pk])
                   if obj else None}
        return super().changeform_view(request, object_id, form_url, {**context, **(extra_context or {})})

    def run_step(self, request, obj, key, reason=""):
        try:
            message = workflow.perform(obj, key, request.user, reason)
        except ValidationError as exc:
            self.message_user(request, f"{obj.number}: {' '.join(exc.messages)}", messages.ERROR)
            return False
        if getattr(obj, "go_to", None) is not None and not message:
            return True
        self.message_user(request, message or _("%(doc)s is now: %(status)s.") % {
            "doc": obj.number, "status": obj.get_status_display()},
            messages.WARNING if message else messages.SUCCESS)
        return True

    def _after_save(self, request, obj, default):
        key = next((k[6:] for k in request.POST if k.startswith("_step-")), None)
        if key is None:
            return default(request, obj)
        self.run_step(request, obj, key)
        return self.to_document(obj)

    def to_document(self, obj):
        target = getattr(obj, "go_to", None)
        if target is not None:   # the step made another document: open it
            return HttpResponseRedirect(
                reverse(f"admin:{target._meta.app_label}_{target._meta.model_name}_change", args=[target.pk]))
        return HttpResponseRedirect(
            reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_change", args=[obj.pk]))

    def response_change(self, request, obj):
        return self._after_save(request, obj, super().response_change)

    def response_add(self, request, obj, post_url_continue=None):
        return self._after_save(request, obj, super().response_add)

    def step_view(self, request, pk, key):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        obj = get_object_or_404(self.get_queryset(request), pk=pk)
        if not self.has_view_permission(request, obj):
            raise PermissionDenied
        self.run_step(request, obj, key, request.POST.get("reason", ""))
        return self.to_document(obj)

    # Printing --------------------------------------------------------------

    def print_view(self, request, pk):
        from .models import CompanySettings

        obj = get_object_or_404(self.get_queryset(request), pk=pk)
        if not self.has_view_permission(request, obj):
            raise PermissionDenied
        fields = [f for f in self.without_costs(request, self.form_fields) if isinstance(f, str)]
        fields += [f for f in self.without_costs(request, self.result_fields)]
        header = [(self._label(self, self.model, f), self._value(self, obj, f)) for f in ["number", "status", *fields]]
        tables = []
        for inline in self.get_inline_instances(request, obj):
            names = [n for n in inline.get_fields(request, obj)]
            rows = [[self._value(inline, line, n) for n in names]
                    for line in inline.get_queryset(request).filter(**{inline.fk_name or "document": obj})]
            if rows:
                tables.append({"title": inline.opts.verbose_name_plural,
                               "head": [self._label(inline, inline.model, n) for n in names], "rows": rows})
        return render(request, "admin/document_print.html", {
            "company": CompanySettings.load(), "title": self.opts.verbose_name, "obj": obj,
            "header": [(k, v) for k, v in header if v not in ("", None)], "tables": tables})

    @staticmethod
    def _label(owner, model, name):
        from django.contrib.admin.utils import label_for_field

        return label_for_field(name, model, owner)

    @staticmethod
    def _value(owner, obj, name):
        from datetime import date, datetime
        from decimal import Decimal

        attr = getattr(owner, name, None)
        if callable(attr):
            return attr(obj)
        display = getattr(obj, f"get_{name}_display", None)
        value = display() if display else getattr(obj, name)
        value = value() if callable(value) else value
        if isinstance(value, bool):
            return "✓" if value else ""
        if isinstance(value, Decimal):
            return quantity(value) if "quantity" in name else plain(value)
        if isinstance(value, datetime):
            from django.utils import timezone

            return timezone.localtime(value).strftime("%Y-%m-%d %H:%M")
        if isinstance(value, date):
            return value.isoformat()
        return "" if value is None else value
