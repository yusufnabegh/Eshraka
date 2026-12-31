from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from .models import AuditLog, CompanySettings, CostCenter, ItemGroup, UnitOfMeasure, Warehouse
from .numbering import NumberRange

admin.site.site_header = _("Eshraka ERP")
admin.site.site_title = _("Eshraka ERP")
admin.site.index_title = _("Home")


@admin.register(CompanySettings)
class CompanySettingsAdmin(admin.ModelAdmin):
    fieldsets = (
        (_("Company"), {"fields": ("company_name_ar", "company_name_en", "tax_number", "currency",
                                   "fiscal_year_start_month", "vat_rate")}),
        (_("Approval limits"), {"fields": ("purchasing_officer_limit", "manager_limit")}),
        (_("Sales rules"), {"fields": ("default_deposit_percent", "minimum_margin_percent", "maximum_discount_percent")}),
        (_("Purchasing and stock rules"), {"fields": ("price_tolerance_percent", "receipt_tolerance_percent",
                                                      "match_tolerance_percent", "count_tolerance_percent")}),
        (_("Accounting rules"), {"fields": ("allow_manual_entries",)}),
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
    """Until the production and projects modules exist, job orders and projects
    are added here by hand. Those modules will then add their own rows, and
    their kinds leave this list."""

    BASIC = ("showroom", "factory", "admin", "job", "project")
    list_display = ("code", "name_ar", "name_en", "kind", "parent", "active")
    list_filter = ("kind", "active")
    fields = ("code", "name_ar", "name_en", "kind", "active")

    def has_change_permission(self, request, obj=None):
        return (obj is None or obj.kind in self.BASIC) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return (obj is None or obj.kind in self.BASIC) and super().has_delete_permission(request, obj)

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == "kind":
            kwargs["choices"] = [c for c in CostCenter.Kind.choices if c[0] in self.BASIC]
        return super().formfield_for_choice_field(db_field, request, **kwargs)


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


@admin.register(NumberRange)
class NumberRangeAdmin(admin.ModelAdmin):
    list_display = ("name", "first", "last", "last_given", "left")
    list_filter = ("object",)
    list_select_related = ("group",)
    fields = ("object", "category", "group", "first", "last", "last_given", "left")
    readonly_fields = ("last_given", "left")

    def get_readonly_fields(self, request, obj=None):
        # What a range is for stays fixed; only its numbers can change.
        return self.readonly_fields + (("object", "category", "group") if obj else ())

    @admin.display(description=_("number range"), ordering="first")
    def name(self, obj):
        return f"{obj.get_object_display()} - {obj.group or obj.get_category_display()}"

    @admin.display(description=_("last number given"))
    def last_given(self, obj):
        return str(obj.current) if obj.current else "-"

    @admin.display(description=_("numbers left"))
    def left(self, obj):
        return obj.left if obj.pk else "-"

    def has_delete_permission(self, request, obj=None):
        return (obj is None or not obj.current) and super().has_delete_permission(request, obj)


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


# Users: show (and let the administrator set) "must choose a new password".
from django.contrib.auth import get_user_model  # noqa: E402
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin  # noqa: E402

from .models import PasswordStatus  # noqa: E402


class PasswordStatusInline(admin.StackedInline):
    model = PasswordStatus
    fk_name = "user"
    can_delete = False
    fields = ("must_change", "set_by", "changed_at")
    readonly_fields = ("set_by", "changed_at")
    extra = 0
    max_num = 1


User = get_user_model()
admin.site.unregister(User)


@admin.register(User)
class EshrakaUserAdmin(BaseUserAdmin):
    inlines = (PasswordStatusInline,)
    list_display = BaseUserAdmin.list_display + ("must_change_password",)

    @admin.display(boolean=True, description=_("must choose a new password at next login"))
    def must_change_password(self, obj):
        return PasswordStatus.must_change_for(obj)

    def save_model(self, request, obj, form, change):
        # Everyone works through these screens, so a new user can sign in straight away.
        # What they can see and do comes from the role (group) they are given.
        if not change:
            obj.is_staff = True
        super().save_model(request, obj, form, change)

    def get_inlines(self, request, obj):
        return self.inlines if obj else ()
