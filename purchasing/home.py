from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from core.document_admin import plain
from core.documents import Status
from core.home import Alert, Card, register
from core.models import CompanySettings

from .models import PurchaseOrder, PurchaseRequest, Supplier, SupplierDeposit, SupplierInvoice, SupplierPayment
from .reports import deposit_rows, due_invoices, late_orders
from .services import LEVELS, PERMS, compare_with_ledger

SEES = "inventory.view_stock_value"
MONEYS = "purchasing.view_supplierpayment"


def screen(model, status):
    return reverse(f"admin:purchasing_{model._meta.model_name}_changelist") + f"?status__exact={status}"


def reach(user):
    """The highest amount level this person may approve, or -1."""
    return max((i for i, perm in enumerate(PERMS) if user.has_perm(f"purchasing.{perm}")), default=-1)


def requests(user):
    levels = LEVELS[:reach(user) + 1]
    qs = PurchaseRequest.objects.filter(status=Status.SUBMITTED, approval_level__in=levels).exclude(created_by=user)
    return qs.count(), screen(PurchaseRequest, Status.SUBMITTED)


def orders(user):
    settings, top = CompanySettings.load(), reach(user)
    count = 0
    if top >= 1:
        for total in PurchaseOrder.objects.filter(status=Status.SUBMITTED).exclude(created_by=user).values_list("net_total", flat=True):
            count += LEVELS.index(settings.approver_level(total)) <= top
    return count, screen(PurchaseOrder, Status.SUBMITTED)


def plain_count(model, status):
    return lambda user: (model.objects.filter(status=status).count(), screen(model, status))


def others(model, status):
    return lambda user: (model.objects.filter(status=status).exclude(created_by=user).count(), screen(model, status))


def due(user):
    return due_invoices().count(), reverse("report", args=["payment-plan"])


def owed(user):
    total = sum((i.open_amount for i in SupplierInvoice.objects.filter(status=Status.POSTED)), 0)
    return f"{plain(total)} EGP", reverse("report", args=["supplier-ageing"])


register(
    Card("owed-suppliers", _("Owed to suppliers"), MONEYS, "purchasing", owed),
    Alert("buying-ledger", _("Supplier documents and accounts do not agree"), MONEYS, "purchasing",
          lambda user: (sum(a != b for _x, a, b in compare_with_ledger()), reverse("report", args=["purchasing-vs-ledger"])),
          urgent=True),
    Alert("requests", _("Purchase requests waiting for your approval"), SEES, "purchasing", requests, urgent=True),
    Alert("orders", _("Purchase orders waiting for your approval"), SEES, "purchasing", orders, urgent=True),
    Alert("differences", _("Supplier invoices that do not match the order"), "purchasing.accept_difference", "purchasing",
          others(SupplierInvoice, Status.SUBMITTED), urgent=True),
    Alert("payments", _("Payments waiting for your approval"), "purchasing.approve_supplierpayment", "purchasing",
          others(SupplierPayment, Status.SUBMITTED), urgent=True),
    Alert("deposits", _("Deposits waiting for your approval"), "purchasing.approve_supplierpayment", "purchasing",
          others(SupplierDeposit, Status.SUBMITTED), urgent=True),
    Alert("deposits-back", _("Deposits the supplier must return"), "purchasing.post_supplierdeposit", "purchasing",
          lambda user: (sum(row[-1]["level"] == "bad" for row in deposit_rows(None, {})), reverse("report", args=["open-deposits"]))),
    Alert("suppliers", _("Suppliers waiting for your approval"), "purchasing.approve_supplier", "purchasing",
          lambda user: (Supplier.objects.filter(approved=False, active=True).exclude(changed_by=user).count(),
                        reverse("admin:purchasing_supplier_changelist") + "?approved__exact=0")),
    Alert("to-order", _("Approved requests to order"), "purchasing.add_purchaseorder", "purchasing",
          plain_count(PurchaseRequest, Status.APPROVED)),
    Alert("accepted", _("Accepted invoices to post"), "purchasing.post_supplierinvoice", "purchasing",
          plain_count(SupplierInvoice, Status.APPROVED)),
    Alert("late", _("Late deliveries"), "purchasing.view_purchaseorder", "purchasing",
          lambda user: (late_orders().count(), reverse("report", args=["open-orders"]))),
    Alert("due", _("Supplier invoices due within 7 days"), "purchasing.add_supplierpayment", "purchasing", due),
)
