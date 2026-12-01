"""Stock movements that change value: issues, offcuts, count differences."""

from ..registry import rule
from ._helpers import cr, dr


@rule("stock.issued_to_production", required=("cost",),
      description="Material issued to a work order moves from raw materials to work in progress")
def issued_to_production(e, acc):
    cost = e.amount("cost")
    return [dr(acc("inventory_wip"), cost, e), cr(acc("inventory_raw"), cost, e)]


@rule("stock.issued_to_project", required=("cost",),
      description="Material issued to a project site is charged to the project")
def issued_to_project(e, acc):
    cost = e.amount("cost")
    return [dr(acc("project_costs"), cost, e), cr(acc("inventory_raw"), cost, e)]


@rule("stock.offcuts_returned", required=("value",),
      description="Reusable offcuts go back to stock with their value instead of being written off")
def offcuts_returned(e, acc):
    value = e.amount("value")
    return [dr(acc("inventory_offcuts"), value, e), cr(acc("inventory_wip"), value, e)]


@rule("stock.count_loss", required=("value",), description="Stock count found less than the system (approved)")
def count_loss(e, acc):
    value = e.amount("value")
    return [dr(acc("stock_count_differences"), value, e), cr(acc("inventory_raw"), value, e)]


@rule("stock.count_gain", required=("value",), description="Stock count found more than the system (approved)")
def count_gain(e, acc):
    value = e.amount("value")
    return [dr(acc("inventory_raw"), value, e), cr(acc("stock_count_differences"), value, e)]
