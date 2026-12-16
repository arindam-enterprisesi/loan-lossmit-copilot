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


def parameter_line(p: Parameter) -> str:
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
    lines = [parameter_line(p) for p in found]
    return [
        {"ref": ref, "source": source, "heading": ref, "lines": lines, "quoted": False,
         "withheld": 0}
    ]  # fmt: skip


# What each value means, worded to match how app.services.personal_loan applies it. A bare label
# such as "score elevated from" is easy to read the wrong way round.
MEANINGS = {
    "dsr_low_max": "A debt service ratio up to {v} counts as low risk.",
    "dsr_target_max": "A debt service ratio up to {v} is within policy. Above {v} it is flagged "
    "for review, with no exception record.",
    "dsr_exception_above": "A debt service ratio above {v} needs an exception.",
    "dsr_prohibited_above": "The highest debt service ratio is {v}. Above {v} it is prohibited.",
    "unsecured_net_multiple": "Total unsecured debt up to {v} is within policy. More needs an "
    "exception.",
    "term_min_months": "The shortest term is {v}. Shorter needs an exception.",
    "term_max_months": "The longest term is {v}. Longer is prohibited.",
    "amount_min": "The smallest loan is {v}. Smaller needs an exception.",
    "amount_max": "The largest loan is {v}. Larger needs an exception.",
    "variable_income_reduction": "Overtime and bonus income is reduced by {v} before it counts.",
    "other_income_reduction": "Other income, such as tourism, seasonal, commission or remittance "
    "income, is reduced by {v} before it counts.",
    "stress_add_on": "A variable rate is also tested with {v} added to it.",
    "country_stress_rate": "The test of a variable rate uses at least {v}.",
    "portfolio_exception_share_max": "Across all loans, exceptions should be at most {v}.",
    "portfolio_high_dsr_share_max": "Across all loans, files with a high debt service ratio "
    "should be at most {v}.",
    "age_min": "An applicant must be at least {v} old. Younger is prohibited.",
    "living_cost_per_member": "Living costs count as at least {v} a month for each household "
    "member.",
    "residual_income_min": "At least {v} a month must be left after debts and living costs. Less "
    "is outside policy.",
    "pensionable_age": "Pensionable age is {v}. A loan running past it gets enhanced review.",
    "short_tenure_months": "Less than {v} with the employer is flagged for review.",
    "score_min": "The credit score scale starts at {v}.",
    "score_max": "The credit score scale ends at {v}.",
    "score_low_from": "A credit score of {v} or more is the low risk band.",
    "score_standard_from": "A credit score from {v} up to the low risk band is the standard band.",
    "score_elevated_from": "A credit score from {v} up to the standard band is the elevated band, "
    "flagged for review. A score below {v} is outside policy.",
    "arrears_days": "Arrears of {v} or more past due need specialist review.",
    "arrears_lookback_months": "Arrears are looked at over the last {v}.",
    "officer_exposure_max": "Total unsecured debt above {v} needs a second person to review.",
    "senior_exposure_max": "A Senior Credit Officer covers total unsecured debt up to {v}.",
    "revised_terms_days": "Revised terms stay open for {v}.",
    "payslip_max_age_days": "The newest payslip must be at most {v} old at submission.",
    "address_max_age_days": "The proof of address must be at most {v} old at submission.",
    "job_letter_max_age_days": "The job letter must be at most {v} old at submission.",
    "statement_max_age_days": "The newest bank statement must be at most {v} old at submission.",
    "rate_low": "The yearly interest rate for low risk is {v}.",
    "rate_standard": "The yearly interest rate for standard risk is {v}.",
    "rate_elevated": "The yearly interest rate for elevated risk is {v}.",
}


def _shown_value(p: Parameter) -> str:
    if p.value is None or p.status != "confirmed":
        return "not set"
    value = Decimal(p.value)
    if p.unit == "ratio":
        return f"{(value * 100).normalize():f}%"
    if p.unit == "percent":
        return f"{value}%"
    if p.unit == "bbd":
        return f"BBD {value:,}"
    if p.unit == "multiple":
        return f"{value} times net monthly income"
    if p.unit == "score":
        return f"{value}"
    return f"{value} {p.unit}"


def parameter_meaning(p: Parameter) -> str | None:
    """What a confirmed value means, as a sentence ("An applicant must be at least 18 years old.").
    None when the value is not set or no sentence is written for it."""
    shown = _shown_value(p)
    meaning = MEANINGS.get(p.key) if shown != "not set" else None
    return meaning.format(v=shown) if meaning else None


def library(on: date) -> dict[str, dict[str, Any]]:
    """The whole personal loan policy by ID: each value in force or still to come, then the
    v0.9 quotes. It is small enough to be read in full, so nothing has to be searched for."""
    entries: dict[str, dict[str, Any]] = {}
    for p in get_pack().parameters:
        if p.effective_to is not None and on > p.effective_to:
            continue
        name = p.key.replace("_", " ").replace("dsr", "debt service ratio")
        shown = _shown_value(p)
        meaning = MEANINGS.get(p.key) if shown != "not set" else None
        line = meaning.format(v=shown) if meaning else f"{name}: {shown}"
        dates = ", ".join(
            f"{word} {day}"
            for word, day in (("from", p.effective_from), ("to", p.effective_to))
            if day is not None
        )
        if dates:
            line = f"{line} Applies {dates}."
        source = (
            "Barbados rate sheet"
            if p.id.startswith("RS-")
            else "Barbados addendum"
            if p.id.startswith("BB-")
            else "Retail Credit Policy v0.9 (draft template)"
        )
        entries[p.id] = {
            "title": name,
            "source": f"{source}, illustrative",
            "lines": [line],
        }
    for clause in load_clauses().clauses:
        lines = [line for line in clause.lines if not DECISION_WORDING.search(line)]
        if lines and not DECISION_WORDING.search(clause.heading):
            entries[clause.ref] = {
                "title": clause.heading,
                "source": "Retail Credit Policy v0.9 (draft template), illustrative",
                "lines": lines,
            }
    return entries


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
