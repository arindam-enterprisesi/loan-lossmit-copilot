"""The synthetic credit bureau (config/synthetic_bureau.yaml). A demo stand-in only."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "synthetic_bureau.yaml"


class BureauDebt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lender: str
    kind: str
    balance: Decimal
    monthly_payment: Decimal


class BureauRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: int | None
    worst_days_past_due: int
    debts: list[BureauDebt]


class Bureau(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    label: Literal["illustrative", "authoritative"]
    records: dict[str, BureauRecord]


@lru_cache
def get_bureau() -> Bureau:
    with DEFAULT_PATH.open(encoding="utf-8") as fh:
        return Bureau.model_validate(yaml.safe_load(fh))


def lookup(id_number: str | None) -> BureauRecord | None:
    return get_bureau().records.get((id_number or "").strip())
