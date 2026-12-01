"""Business events: what modules announce when money or material moves.

A module never builds accounting lines. It publishes an event such as
    BusinessEvent(type="stock.issued_to_production", date=..., key="WO-15/issue-3",
                  amounts={"cost": Decimal("12100")})
and the posting layer turns it into a balanced entry using the rules in
posting/rules/ and the account mappings in settings.
"""

from dataclasses import dataclass, field
from datetime import date as date_type
from decimal import Decimal


@dataclass
class BusinessEvent:
    type: str                    # e.g. "purchase.supplier_invoice"
    date: date_type
    key: str                     # unique id of the business document line; posting twice is ignored
    amounts: dict = field(default_factory=dict)   # name -> Decimal
    memo: str = ""
    reference: str = ""
    cost_center: object = None   # core.CostCenter, e.g. the project
    options: dict = field(default_factory=dict)   # rule-specific choices, e.g. {"channel": "showroom"}

    def amount(self, name, required=True):
        value = self.amounts.get(name)
        if value is None:
            if required:
                raise KeyError(name)
            return Decimal("0")
        return Decimal(value)

    @property
    def source_event(self):
        return f"{self.type}:{self.key}"
