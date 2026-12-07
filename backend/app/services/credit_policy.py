"""The personal loan policy pack: three versioned files in backend/config/credit_policy.

A parameter is used only when it is confirmed, has a value and is in effect on the date asked
for. Anything else reads as ``None``, and the checks that need it say "Cannot check".
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

DEFAULT_PACK_DIR = Path(__file__).resolve().parents[2] / "config" / "credit_policy"
FILES = ("base", "bb_addendum", "bb_rates")
# Words CLAUDE.md rule 3 keeps off every screen, the policy's own lines included.
DECISION_WORDING = re.compile(
    r"\b(approv\w*|den(y|ies|ied|ial)|offer\w*|eligib\w*|qualif\w*)", re.I
)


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


class Clause(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: str
    heading: str
    lines: list[str]


class ClauseFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    label: Literal["illustrative", "authoritative"]
    source: str
    clauses: list[Clause]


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


@lru_cache
def load_clauses() -> ClauseFile:
    raw = (DEFAULT_PACK_DIR / "clauses.yaml").read_text(encoding="utf-8")
    return ClauseFile.model_validate(yaml.safe_load(raw))


def _parameter_line(p: Parameter) -> str:
    value = f"{p.value} {p.unit}" if p.value is not None else "no value"
    dates = "".join(
        f", {word} {day}"
        for word, day in (("from", p.effective_from), ("to", p.effective_to))
        if day is not None
    )
    name = p.key.replace("_", " ")
    return f"{name}: {value}{dates} ({p.basis}: {p.source}; {p.status})"


def _from_parameters(ref: str, found: list[Parameter], source: str) -> list[dict[str, Any]]:
    if not found:
        return []
    lines = [_parameter_line(p) for p in found]
    return [
        {"ref": ref, "source": source, "heading": ref, "lines": lines, "quoted": False,
         "withheld": 0}
    ]  # fmt: skip


def passages_for(clause: str) -> list[dict[str, Any]]:
    """The text behind a rule's citation, such as ``v0.9 s8, s9.3, App A`` or ``BB-07``.

    v0.9 lines are quotes from the policy. Addendum and rate sheet entries are built from the
    parameters in force in this pack, so a value is written in one place only.
    """
    quotes = load_clauses()
    by_ref = {c.ref: c for c in quotes.clauses}
    parameters = get_pack().parameters
    found: list[dict[str, Any]] = []
    for part in (p.strip() for p in clause.split(",")):
        if part.startswith("BB-"):
            matching = [p for p in parameters if p.id == part or p.id.startswith(f"{part}-")]
            found += _from_parameters(part, matching, "Barbados addendum (illustrative)")
        elif part == "rate sheet":
            rates = [p for p in parameters if p.key.startswith("rate_")]
            found += _from_parameters(part, rates, "Barbados rate sheet (illustrative)")
        else:
            ref = part if part.startswith("v0.9 ") else f"v0.9 {part}"
            if (c := by_ref.get(ref)) is not None:
                shown = [line for line in c.lines if not DECISION_WORDING.search(line)]
                found.append(
                    {"ref": c.ref, "source": quotes.source, "heading": c.heading,
                     "lines": shown, "quoted": True, "withheld": len(c.lines) - len(shown)}
                )  # fmt: skip
    return found
