"""The personal loan policy pack: three versioned files in backend/config/credit_policy.

A parameter is used only when it is confirmed, has a value and is in effect on the date asked
for. Anything else reads as ``None``, and the checks that need it say "Cannot check".
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

DEFAULT_PACK_DIR = Path(__file__).resolve().parents[2] / "config" / "credit_policy"
FILES = ("base", "bb_addendum", "bb_rates")


class Parameter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    key: str
    value: str | None
    unit: str
    basis: Literal["policy", "public", "proposed", "open"]
    source: str
    status: Literal["confirmed", "unconfirmed"]
    confirmed_by: str | None = None
    confirmed_on: date | None = None
    effective_from: date | None = None
    effective_to: date | None = None


class PolicyFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    label: Literal["illustrative", "authoritative"]
    parameters: list[Parameter]


@dataclass(frozen=True)
class PolicyPack:
    version: str
    content_hash: str
    parameters: tuple[Parameter, ...]

    def parameter(self, key: str, on: date) -> Parameter | None:
        for p in self.parameters:
            if (
                p.key == key
                and p.status == "confirmed"
                and p.value is not None
                and (p.effective_from is None or on >= p.effective_from)
                and (p.effective_to is None or on <= p.effective_to)
            ):
                return p
        return None

    def value(self, key: str, on: date) -> Decimal | None:
        found = self.parameter(key, on)
        return Decimal(found.value) if found is not None and found.value is not None else None


def load_pack(directory: Path | None = None) -> PolicyPack:
    folder = directory or DEFAULT_PACK_DIR
    digest = hashlib.sha256()
    parameters: list[Parameter] = []
    versions: list[str] = []
    for name in FILES:
        raw = (folder / f"{name}.yaml").read_bytes().replace(b"\r\n", b"\n")
        digest.update(raw)
        loaded = PolicyFile.model_validate(yaml.safe_load(raw))
        parameters.extend(loaded.parameters)
        versions.append(loaded.version)
    return PolicyPack(
        version=f"{max(versions)}+{digest.hexdigest()[:8]}",
        content_hash=digest.hexdigest(),
        parameters=tuple(parameters),
    )


@lru_cache
def get_pack() -> PolicyPack:
    return load_pack()
