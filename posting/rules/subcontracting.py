"""Subcontractors (electricians, plumbers, finishing trades) on projects."""

from django.utils.translation import gettext as _

from ..registry import rule
from ._helpers import cr, dr


@rule("subcontract.certificate", required=("certified",),
      description="Certified work: cost to the project, retention held, charge-backs deducted, rest owed")
def certificate(e, acc):
    certified = e.amount("certified")
    retention = e.amount("retention", required=False)
    chargeback = e.amount("chargeback", required=False)
    net = certified - retention - chargeback
    if net < 0:
        raise ValueError(_("Retention and charge-backs are larger than the certified amount."))
    return [
        dr(acc("project_costs"), certified, e, _("Certified work")),
        cr(acc("retention_payable"), retention, e, _("Retention held")),
        cr(acc("project_costs"), chargeback, e, _("Charge-back for extra material")),
        cr(acc("subcontractors_payable"), net, e, _("Payable to subcontractor")),
    ]


@rule("subcontract.retention_released", required=("amount",), description="Retention released after handover")
def retention_released(e, acc):
    amount = e.amount("amount")
    return [dr(acc("retention_payable"), amount, e), cr(acc("subcontractors_payable"), amount, e)]


@rule("subcontract.payment", required=("amount",), description="Paying a subcontractor")
def payment(e, acc):
    amount = e.amount("amount")
    source = "cash" if e.options.get("method") == "cash" else "bank"
    return [dr(acc("subcontractors_payable"), amount, e), cr(acc(source), amount, e)]
