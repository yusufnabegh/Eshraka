from django.contrib import admin

from core.admin import NamedAdmin
from features.registry import ModuleGatedAdmin

from .models import Customer


@admin.register(Customer)
class CustomerAdmin(ModuleGatedAdmin, NamedAdmin):
    module_code = "sales"
    list_display = ("code", "name_ar", "kind", "phone", "old_code", "active")
    list_filter = ("kind", "active")
    search_fields = ("code", "old_code", "name_ar", "name_en", "phone", "tax_number")
    fields = ("code", "kind", "name_ar", "name_en", "phone", "address", "tax_number", "old_code", "notes", "active")
    readonly_fields = ("code",)
