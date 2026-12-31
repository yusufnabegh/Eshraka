"""Which buttons each purchasing document has, and who may press them."""

from django.utils.translation import gettext_lazy as _

from core import workflow
from core.documents import Status
from core.workflow import Step
from inventory.models import GoodsReceipt

from . import services
from .models import PurchaseOrder, PurchaseRequest, Receipt, SupplierDeposit, SupplierInvoice, SupplierPayment

DRAFT, SUBMITTED, APPROVED, POSTED = (Status.DRAFT,), (Status.SUBMITTED,), (Status.APPROVED,), (Status.POSTED,)
P = "purchasing."


def reverse(func):
    return Step("reverse", _("Reverse"), POSTED, P + "reverse_purchasing", func, needs_reason=True, danger=True)


# Approval steps are open to everyone who may see the amounts; the service then checks the person's own limit.
APPROVER = "inventory.view_stock_value"


workflow.register(
    PurchaseRequest,
    Step("fill-reorder", _("Add items below reorder level"), DRAFT, P + "add_purchaserequest", services.fill_reorder),
    Step("submit", _("Send for approval"), DRAFT, P + "add_purchaserequest", services.submit_request),
    Step("approve", _("Approve"), SUBMITTED, APPROVER, services.approve_request, other_person=True),
    Step("send-back", _("Send back"), SUBMITTED, APPROVER, workflow.send_back, needs_reason=True, danger=True),
    Step("order", _("Make a purchase order"), APPROVED, P + "add_purchaseorder", services.order_from_request),
    Step("cancel", _("Cancel"), APPROVED, APPROVER, workflow.cancel, needs_reason=True, danger=True,
         visible=lambda doc: not any(line.ordered for line in doc.lines.all())))

workflow.register(
    PurchaseOrder,
    Step("confirm", _("Confirm the order"), DRAFT, P + "confirm_purchaseorder", services.confirm_order),
    Step("approve", _("Approve"), SUBMITTED, APPROVER, services.approve_order, other_person=True),
    Step("send-back", _("Send back"), SUBMITTED, APPROVER, services.send_order_back, needs_reason=True, danger=True),
    Step("receive", _("Receive goods"), APPROVED, P + "add_receipt", services.receive_order),
    Step("deposit", _("Pay the deposit"), APPROVED, P + "add_supplierdeposit", services.deposit_for_order,
         visible=lambda doc: services.deposit_room(doc) > 0),
    Step("invoice", _("Enter the supplier's invoice"), (Status.APPROVED, Status.CLOSED), P + "add_supplierinvoice",
         services.invoice_order,
         visible=lambda doc: any(line.received_quantity > line.invoiced_quantity for line in doc.lines.all())),
    Step("close", _("Close: the rest will not come"), APPROVED, P + "confirm_purchaseorder", services.close_order,
         needs_reason=True, danger=True, visible=lambda doc: any(line.received_quantity for line in doc.lines.all())),
    Step("cancel", _("Cancel"), APPROVED, P + "confirm_purchaseorder", services.cancel_order, needs_reason=True, danger=True,
         visible=lambda doc: not any(line.received_quantity for line in doc.lines.all())))

workflow.register(
    Receipt,
    Step("post", _("Post"), DRAFT, P + "post_receipt", services.post_receipt), reverse(services.reverse_receipt))

workflow.register(
    SupplierInvoice,
    Step("post", _("Check and post"), DRAFT, P + "post_supplierinvoice", services.post_or_explain),
    Step("accept", _("Accept the difference"), SUBMITTED, P + "accept_difference", services.accept_difference,
         other_person=True, needs_reason=True),
    Step("send-back", _("Send back"), (Status.SUBMITTED, Status.APPROVED), P + "accept_difference", workflow.send_back,
         needs_reason=True, danger=True),
    Step("post-accepted", _("Post"), APPROVED, P + "post_supplierinvoice", services.post_accepted),
    Step("pay", _("Pay"), POSTED, P + "add_supplierpayment", services.pay_invoice, visible=lambda doc: doc.open_amount > 0),
    reverse(services.reverse_invoice))

workflow.register(
    SupplierPayment,
    Step("fill-due", _("Add the invoices that are due"), DRAFT, P + "add_supplierpayment", services.fill_due),
    Step("post", _("Post"), DRAFT, P + "post_supplierpayment", services.post_or_approve_payment),
    Step("approve", _("Approve and post"), SUBMITTED, P + "approve_supplierpayment", services.approve_payment, other_person=True),
    Step("send-back", _("Send back"), SUBMITTED, P + "approve_supplierpayment", workflow.send_back, needs_reason=True, danger=True),
    reverse(services.reverse_payment))

workflow.register(
    SupplierDeposit,
    Step("post", _("Post"), DRAFT, P + "post_supplierdeposit", services.post_or_approve_deposit),
    Step("approve", _("Approve and post"), SUBMITTED, P + "approve_supplierpayment", services.approve_deposit, other_person=True),
    Step("send-back", _("Send back"), SUBMITTED, P + "approve_supplierpayment", workflow.send_back, needs_reason=True, danger=True),
    Step("return", _("The supplier returned the money"), POSTED, P + "post_supplierdeposit", services.return_deposit,
         needs_reason=True, visible=lambda doc: doc.open_amount > 0),
    Step("undo-return", _("Undo the return"), POSTED, P + "reverse_purchasing", services.undo_return, needs_reason=True,
         danger=True, visible=lambda doc: doc.returned > 0),
    Step("reverse", _("Reverse"), POSTED, P + "reverse_purchasing", services.reverse_deposit, needs_reason=True, danger=True))

# Receipts typed on the store screen before purchasing was switched on.
workflow.extend(
    GoodsReceipt,
    Step("purchase-order", _("Make a purchase order"), (Status.DRAFT, Status.POSTED), P + "add_purchaseorder",
         services.order_from_store_receipt, module="purchasing",
         visible=lambda doc: not PurchaseOrder.objects.filter(store_receipt=doc, status=Status.CLOSED).exists()),
    Step("reverse", _("Reverse"), POSTED, "inventory.reverse_stock", services.reverse_store_receipt, needs_reason=True, danger=True))
