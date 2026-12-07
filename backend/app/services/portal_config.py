"""Settings of the borrower portal (config/portal.yaml)."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "portal.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Consent(_Strict):
    key: str
    wording: str


class RequiredDocument(_Strict):
    key: str
    label: str
    types: list[str]


class ProductSpec(_Strict):
    label: str
    currency: str
    documents: list[RequiredDocument]


class PortalConfig(_Strict):
    version: str
    label: Literal["illustrative", "authoritative"]
    income_difference_review: Decimal
    intake_messages: dict[str, str]
    consents: list[Consent]
    products: dict[str, ProductSpec]


@lru_cache
def get_portal_config() -> PortalConfig:
    with DEFAULT_PATH.open(encoding="utf-8") as fh:
        return PortalConfig.model_validate(yaml.safe_load(fh))
