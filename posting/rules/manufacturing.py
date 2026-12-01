"""Factory: labour and overhead charged to work orders, finished goods, scrap."""

from ..registry import rule
from ._helpers import cr, dr


@rule("mfg.labour_applied", required=("cost",), description="Workstation hours charged to a work order")
def labour_applied(e, acc):
    cost = e.amount("cost")
    return [dr(acc("inventory_wip"), cost, e), cr(acc("labour_applied"), cost, e)]


@rule("mfg.overhead_applied", required=("cost",), description="Factory overhead charged to a work order")
def overhead_applied(e, acc):
    cost = e.amount("cost")
    return [dr(acc("inventory_wip"), cost, e), cr(acc("overhead_applied"), cost, e)]


@rule("mfg.finished", required=("cost",), description="Finished pieces move from work in progress to finished goods")
def finished(e, acc):
    cost = e.amount("cost")
    return [dr(acc("inventory_finished"), cost, e), cr(acc("inventory_wip"), cost, e)]


@rule("mfg.scrap", required=("value",), description="Material lost as scrap is written off from work in progress")
def scrap(e, acc):
    value = e.amount("value")
    return [dr(acc("manufacturing_scrap"), value, e), cr(acc("inventory_wip"), value, e)]
