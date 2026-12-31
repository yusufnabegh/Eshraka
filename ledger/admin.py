from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from . import services
from .models import Account, FiscalPeriod, JournalEntry, JournalLine


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "name_en", "type", "parent", "is_group", "documents_only", "active")
    list_filter = ("type", "is_group", "active")
    search_fields = ("code", "name_ar", "name_en")


@admin.register(FiscalPeriod)
class FiscalPeriodAdmin(admin.ModelAdmin):
    list_display = ("__str__", "locked", "locked_by", "locked_at")
    readonly_fields = ("locked", "locked_by", "locked_at")
    actions = ["lock_selected"]

    def get_readonly_fields(self, request, obj=None):
        # Another year or month on a locked row would open the locked month again.
        return self.readonly_fields + (("year", "month") if obj else ())

    @admin.action(description=_("Lock the selected months"), permissions=["lock"])
    def lock_selected(self, request, queryset):
        for period in queryset:
            try:
                services.lock_period(period.year, period.month, request.user)
            except ValidationError as exc:
                self.message_user(request, " ".join(exc.messages), messages.ERROR)
                return
        self.message_user(request, _("Months locked."), messages.SUCCESS)

    def has_lock_permission(self, request):
        return request.user.has_perm("ledger.lock_fiscalperiod")


class JournalLineInline(admin.TabularInline):
    model = JournalLine
    extra = 2
    fields = ("account", "debit", "credit", "cost_center", "description")
    autocomplete_fields = ("account",)

    def has_add_permission(self, request, obj=None):
        return not (obj and obj.is_posted) and services.manual_entries_allowed() \
            and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return not (obj and obj.is_posted) and services.manual_entries_allowed() \
            and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not (obj and obj.is_posted) and super().has_delete_permission(request, obj)


@admin.register(JournalEntry)
class JournalEntryAdmin(admin.ModelAdmin):
    list_display = ("number", "date", "memo", "source", "status", "created_by", "posted_by")
    list_filter = ("status", "source", "date")
    search_fields = ("number", "memo", "reference")
    date_hierarchy = "date"
    inlines = [JournalLineInline]
    readonly_fields = ("number", "source", "source_event", "status", "reversal_of", "created_by", "created_at",
                       "posted_by", "posted_at")
    actions = ["post_selected", "reverse_selected"]

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.is_posted:
            return [f.name for f in self.model._meta.fields]
        return self.readonly_fields

    def has_delete_permission(self, request, obj=None):
        if obj and obj.is_posted:
            return False
        return super().has_delete_permission(request, obj)

    def has_add_permission(self, request):
        return super().has_add_permission(request) and services.manual_entries_allowed()

    def has_change_permission(self, request, obj=None):
        """While manual entries are off, old drafts can be read and deleted, not edited."""
        if obj is not None and not services.manual_entries_allowed():
            return False
        return super().has_change_permission(request, obj)

    def get_changeform_initial_data(self, request):
        return {"date": timezone.localdate(), **super().get_changeform_initial_data(request)}

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
            obj.source = JournalEntry.Source.MANUAL
        super().save_model(request, obj, form, change)

    @admin.action(description=_("Post the selected entries"), permissions=["post"])
    def post_selected(self, request, queryset):
        done = 0
        for entry in queryset.filter(status=JournalEntry.Status.DRAFT):
            try:
                services.post(entry, request.user)
                done += 1
            except ValidationError as exc:
                self.message_user(request, f"{entry.number}: {' '.join(exc.messages)}", messages.ERROR)
        if done:
            self.message_user(request, _("%(n)d entries posted.") % {"n": done}, messages.SUCCESS)

    @admin.action(description=_("Reverse the selected entries"), permissions=["reverse"])
    def reverse_selected(self, request, queryset):
        for entry in queryset:
            if entry.source == JournalEntry.Source.AUTOMATIC:
                self.message_user(request, _("%(num)s came from a document. Reverse the document instead, so that "
                                             "stock and accounts stay equal.") % {"num": entry.number}, messages.ERROR)
                continue
            try:
                rev = services.reverse(entry, request.user)
                self.message_user(request, _("%(a)s reversed by %(b)s.") % {"a": entry.number, "b": rev.number},
                                  messages.SUCCESS)
            except ValidationError as exc:
                self.message_user(request, f"{entry.number}: {' '.join(exc.messages)}", messages.ERROR)

    def has_post_permission(self, request):
        return request.user.has_perm("ledger.post_journalentry") and services.manual_entries_allowed()

    def has_reverse_permission(self, request):
        return request.user.has_perm("ledger.reverse_journalentry")
