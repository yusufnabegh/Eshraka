from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from .models import AuditLog, CompanySettings, CostCenter, ItemGroup, UnitOfMeasure, Warehouse

admin.site.site_header = _("Eshraka ERP")
admin.site.site_title = _("Eshraka ERP")
admin.site.index_title = _("Home")


@admin.register(CompanySettings)
class CompanySettingsAdmin(admin.ModelAdmin):
    fieldsets = (
        (_("Company"), {"fields": ("company_name_ar", "company_name_en", "tax_number", "currency",
                                   "fiscal_year_start_month", "vat_rate")}),
        (_("Approval limits"), {"fields": ("purchasing_officer_limit", "manager_limit")}),
        (_("Sales rules"), {"fields": ("default_deposit_percent", "minimum_margin_percent")}),
    )

    def has_add_permission(self, request):
        return not CompanySettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


class NamedAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "name_en", "active")
    list_filter = ("active",)
    search_fields = ("code", "name_ar", "name_en")


@admin.register(CostCenter)
class CostCenterAdmin(NamedAdmin):
    list_display = ("code", "name_ar", "name_en", "kind", "active")
    list_filter = ("kind", "active")


@admin.register(Warehouse)
class WarehouseAdmin(NamedAdmin):
    list_display = ("code", "name_ar", "name_en", "kind", "active")
    list_filter = ("kind", "active")


@admin.register(UnitOfMeasure)
class UnitOfMeasureAdmin(NamedAdmin):
    pass


@admin.register(ItemGroup)
class ItemGroupAdmin(NamedAdmin):
    list_display = ("code", "name_ar", "name_en", "parent", "active")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("at", "user", "action", "model", "object_id", "summary")
    list_filter = ("action", "model")
    search_fields = ("summary", "object_id", "user__username")
    date_hierarchy = "at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
