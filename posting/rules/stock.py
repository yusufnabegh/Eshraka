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
    return [dr(acc("stock_count_differences"), value, e), cr(acc(e.options.get("stock", "inventory_raw")), value, e)]


@rule("stock.count_gain", required=("value",), description="Stock count found more than the system (approved)")
def count_gain(e, acc):
    value = e.amount("value")
    return [dr(acc(e.options.get("stock", "inventory_raw")), value, e), cr(acc("stock_count_differences"), value, e)]


# The rules below take the accounts from the document: "stock" is the warehouse's
# stock account, "cost" is where the cost object keeps its cost.

@rule("stock.opening", required=("value",), description="Opening stock from the approved count")
def opening(e, acc):
    value = e.amount("value")
    return [dr(acc(e.options.get("stock", "inventory_raw")), value, e), cr(acc("opening_equity"), value, e)]


@rule("stock.issued", required=("cost",), description="Material issued to a job order, project or cost centre")
def issued(e, acc):
    cost = e.amount("cost")
    return [dr(acc(e.options.get("cost", "inventory_wip")), cost, e),
            cr(acc(e.options.get("stock", "inventory_raw")), cost, e)]


@rule("stock.returned", required=("cost",), description="Unused material comes back to the store")
def returned(e, acc):
    cost = e.amount("cost")
    return [dr(acc(e.options.get("stock", "inventory_raw")), cost, e),
            cr(acc(e.options.get("cost", "inventory_wip")), cost, e)]


@rule("stock.transferred", required=("value",), description="Stock moves between warehouses with different accounts")
def transferred(e, acc):
    value = e.amount("value")
    return [dr(acc(e.options.get("to", "inventory_offcuts")), value, e),
            cr(acc(e.options.get("stock", "inventory_raw")), value, e)]


@rule("stock.value_up", required=("value",), description="Approved cost correction: the stock is worth more")
def value_up(e, acc):
    value = e.amount("value")
    return [dr(acc(e.options.get("stock", "inventory_raw")), value, e),
            cr(acc(e.options.get("against", "stock_revaluation")), value, e)]


@rule("stock.value_down", required=("value",), description="Approved cost correction: the stock is worth less")
def value_down(e, acc):
    value = e.amount("value")
    return [dr(acc(e.options.get("against", "stock_revaluation")), value, e),
            cr(acc(e.options.get("stock", "inventory_raw")), value, e)]
