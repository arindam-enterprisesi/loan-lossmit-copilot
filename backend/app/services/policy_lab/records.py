"""One past application: what the checks read, what a person recorded and how the loan went."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import date
from decimal import Decimal
from typing import Any

from app.services.personal_loan import Inputs

_DECIMALS = (
    "amount",
    "gross_income",
    "variable_income",
    "other_income",
    "net_income",
    "housing_cost",
    "living_costs",
    "debt_payments",
    "unsecured_balance",
    "settled_payments",
    "settled_balance",
    "settled_unsecured",
)
_DATES = ("reference_date", "date_of_birth", "id_expires_on")


def inputs_from_json(data: dict[str, Any]) -> Inputs:
    """The reverse of ``Inputs.to_json``."""
    known = {f.name for f in fields(Inputs)}
    values = {k: v for k, v in data.items() if k in known}
    for key in _DECIMALS:
        if values.get(key) is not None:
            values[key] = Decimal(values[key])
    for key in _DATES:
        if values.get(key) is not None:
            values[key] = date.fromisoformat(values[key])
    values["missing"] = tuple(values.get("missing") or ())
    values["checks"] = tuple((k, r) for k, r in values.get("checks") or ())
    values["document_dates"] = tuple((k, d) for k, d in values.get("document_dates") or ())
    return Inputs(**values)


@dataclass(frozen=True)
class Record:
    reference: str
    inputs: Inputs
    identity_check: str | None = None  # clear|issue_found; None means not recorded
    fraud_check: str | None = None
    outcome: str | None = None  # what a person recorded at the time
    booked: bool = False
    booked_amount: Decimal | None = None
    booked_term_months: int | None = None
    months_on_book: int | None = None
    worst_days_past_due_12m: int | None = None
    loss_amount: Decimal | None = None

    def to_json(self) -> dict[str, Any]:
        def plain(value: Any) -> Any:
            return str(value) if isinstance(value, Decimal) else value

        data = {f.name: plain(getattr(self, f.name)) for f in fields(self) if f.name != "inputs"}
        return {**data, "inputs": self.inputs.to_json()}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Record:
        values = dict(data)
        values["inputs"] = inputs_from_json(values["inputs"])
        for key in ("booked_amount", "loss_amount"):
            if values.get(key) is not None:
                values[key] = Decimal(values[key])
        return cls(**values)
