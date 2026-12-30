from django.contrib import admin

from .models import ModuleSwitch


@admin.register(ModuleSwitch)
class ModuleSwitchAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "name_en", "enabled", "changed_at")
    list_editable = ("enabled",)
    readonly_fields = ("code", "name_ar", "name_en", "changed_at")
    fields = ("code", "name_ar", "name_en", "enabled", "changed_at")

    def has_add_permission(self, request):
        return False  # rows come from the code that installs each module

    def has_delete_permission(self, request, obj=None):
        return False
