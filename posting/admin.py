from django.contrib import admin

from .models import AccountMapping


@admin.register(AccountMapping)
class AccountMappingAdmin(admin.ModelAdmin):
    list_display = ("key", "account")
    autocomplete_fields = ("account",)

    def has_delete_permission(self, request, obj=None):
        return False
