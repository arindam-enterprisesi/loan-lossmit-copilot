"""The case communications' templates and what code puts in them (Feature Design 9, research R14).

A template is a list of sections. ``fixed`` ones are copied word for word, ``list`` and ``facts``
ones are built here from stored results, and only ``free`` ones are written by AI. This module
loads and checks the templates and settings, reads what the case holds, renders the code-built
sections with the facts a free section may repeat, and fingerprints them, so a draft is known to be
out of date when any of them changes. No model is called here.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import sqlalchemy as sa
import yaml
from pydantic import Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import DraftSectionKind, DraftType, ReportSource, WaterfallOption
from app.db.models import Case, LoanRecord
from app.services import budget_runs, hardship, hardship_runs, recommendation_runs, reports
from app.services.analysis_config import ConfigUse, Label, _Strict
from app.services.completeness_runs import latest_view

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
COMMUNICATIONS_PATH = CONFIG_DIR / "communications.yaml"
TEMPLATES_DIR = CONFIG_DIR / "templates" / "lm"

# What a ``facts`` section may name, and the lists a ``list`` section may be.
BORROWER_VALUES = frozenset({"borrower_name", "case_ref"})
VALUE_NAMES = BORROWER_VALUES | {
    "investor",
    "months_delinquent",
    "unpaid_balance",
    "arrears",
    "monthly_payment",
    "hardship_reasons",
    "hardship_duration",
    "hardship_intent",
    "monthly_surplus",
    "gross_monthly_income",
    "foreclosure_loss",
    "modification_cost",
    "advantage",
}
BORROWER_LISTS = frozenset({"outstanding_items"})
LIST_SOURCES = BORROWER_LISTS | {"options", "open_items", "compliance_points"}

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
OPTION_NAMES = {
    WaterfallOption.REPAYMENT_PLAN.value: "Repayment plan",
    WaterfallOption.FORBEARANCE.value: "Forbearance",
    WaterfallOption.PAYMENT_DEFERRAL.value: "Payment deferral",
    WaterfallOption.LOAN_MODIFICATION.value: "Loan modification",
    WaterfallOption.SHORT_SALE.value: "Short sale",
    WaterfallOption.DEED_IN_LIEU.value: "Deed-in-lieu",
}


class CommunicationsConfig(_Strict):
    version: str = Field(min_length=1)
    label: Label
    source: str = Field(min_length=1)
    promise_phrases: list[str] = Field(min_length=1)
    internal_only_patterns: list[str] = Field(min_length=1)
    missing_months_line: str
    nothing_listed: str = Field(min_length=1)
    not_held: str = Field(min_length=1)

    @field_validator("internal_only_patterns")
    @classmethod
    def _patterns_compile(cls, value: list[str]) -> list[str]:
        for pattern in value:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"{pattern!r} is not a regular expression: {exc}") from exc
        return value

    @field_validator("missing_months_line")
    @classmethod
    def _names_the_months(cls, value: str) -> str:
        if "{months}" not in value:
            raise ValueError("missing_months_line needs {months}")
        return value


class SectionTemplate(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    kind: DraftSectionKind
    title: str = Field(min_length=1)
    text: str | None = None  # fixed: the words; facts: lines with {placeholders}
    source: str | None = None  # list: which list code builds
    instructions: str | None = None  # free: what the model is asked to write
    max_chars: int | None = Field(default=None, ge=1, le=4000)  # free: the length limit

    @model_validator(mode="after")
    def _has_what_its_kind_needs(self) -> SectionTemplate:
        needed = {
            DraftSectionKind.FIXED: {"text"},
            DraftSectionKind.FACTS: {"text"},
            DraftSectionKind.LIST: {"source"},
            DraftSectionKind.FREE: {"instructions", "max_chars"},
        }[self.kind]
        given = {n for n in ("text", "source", "instructions", "max_chars") if getattr(self, n)}
        if given != needed:
            raise ValueError(f"{self.id}: a {self.kind.value} section takes {sorted(needed)}")
        named = set(_PLACEHOLDER.findall(self.text or ""))
        if self.kind is DraftSectionKind.FIXED and named:
            raise ValueError(f"{self.id}: fixed text holds no placeholders")
        if unknown := named - VALUE_NAMES:
            raise ValueError(f"{self.id}: unknown placeholders {sorted(unknown)}")
        if self.source and self.source not in LIST_SOURCES:
            raise ValueError(f"{self.id}: there is no list {self.source!r}")
        return self


class DraftTemplate(_Strict):
    id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    label: Label
    source: str = Field(min_length=1)
    type: DraftType
    borrower_facing: bool
    sections: list[SectionTemplate] = Field(min_length=1)

    @model_validator(mode="after")
    def _is_usable(self) -> DraftTemplate:
        if len({s.id for s in self.sections}) != len(self.sections):
            raise ValueError("two sections have the same id")
        if not any(s.kind is DraftSectionKind.FREE for s in self.sections):
            raise ValueError("a template needs a free section")
        if self.borrower_facing:
            for s in self.sections:
                internal = set(_PLACEHOLDER.findall(s.text or "")) - BORROWER_VALUES
                if internal or (s.source and s.source not in BORROWER_LISTS):
                    raise ValueError(f"{s.id}: a borrower-facing draft cannot hold internal facts")
        return self

    def section(self, section_id: str) -> SectionTemplate | None:
        return next((s for s in self.sections if s.id == section_id), None)


@dataclass(frozen=True)
class LoadedTemplate:
    template: DraftTemplate
    content_hash: str

    def use(self) -> ConfigUse:
        t = self.template
        return ConfigUse("templates", t.id, t.version, t.label, t.source, self.content_hash)


@dataclass(frozen=True)
class LoadedCommunications:
    config: CommunicationsConfig
    content_hash: str
    templates: Mapping[DraftType, LoadedTemplate]

    def use(self) -> ConfigUse:
        c = self.config
        return ConfigUse(
            "pipeline_settings", "communications", c.version, c.label, c.source, self.content_hash
        )


def load_communications(
    path: Path | None = None, directory: Path | None = None
) -> LoadedCommunications:
    data = (path or COMMUNICATIONS_PATH).read_bytes()
    templates: dict[DraftType, LoadedTemplate] = {}
    for file in sorted((directory or TEMPLATES_DIR).glob("*.yaml")):
        raw = file.read_bytes()
        loaded = LoadedTemplate(
            DraftTemplate.model_validate(yaml.safe_load(raw)), hashlib.sha256(raw).hexdigest()
        )
        if loaded.template.type in templates:
            raise ValueError(f"two templates for {loaded.template.type.value}")
        templates[loaded.template.type] = loaded
    if missing := sorted(t.value for t in set(DraftType) - set(templates)):
        raise ValueError(f"there is no template for: {', '.join(missing)}")
    config = CommunicationsConfig.model_validate(yaml.safe_load(data))
    return LoadedCommunications(config, hashlib.sha256(data).hexdigest(), templates)


@lru_cache
def get_communications() -> LoadedCommunications:
    return load_communications()


# --- what goes in --------------------------------------------------------------------------------


@dataclass(frozen=True)
class DraftInputs:
    """What the case holds, already as text. ``values`` fill the placeholders, ``workings`` show how
    a figure was worked out, and ``lists`` are the lines of each list."""

    values: Mapping[str, str] = field(default_factory=dict)
    workings: Mapping[str, str] = field(default_factory=dict)
    lists: Mapping[str, Sequence[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Rendered:
    sections: list[dict[str, Any]]  # {id, kind, title, text, sha256, max_chars}
    facts: list[dict[str, str]]  # {ref, value, working}: what a free section may repeat


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def section_json(template: SectionTemplate, text: str) -> dict[str, Any]:
    return {
        "id": template.id,
        "kind": template.kind.value,
        "title": template.title,
        "text": text,
        "sha256": text_hash(text),
        "max_chars": template.max_chars,
    }


def render(template: DraftTemplate, inputs: DraftInputs, config: CommunicationsConfig) -> Rendered:
    """Every section as code writes it, free ones still empty, and the facts the draft rests on:
    the values its ``facts`` sections name and the lines of its lists, nothing else."""
    sections: list[dict[str, Any]] = []
    facts: dict[str, dict[str, str]] = {}

    def value(name: str) -> str:
        found = inputs.values.get(name) or config.not_held
        facts[f"value.{name}"] = {
            "ref": f"value.{name}",
            "value": found,
            "working": inputs.workings.get(name, ""),
        }
        return found

    for s in template.sections:
        text = ""
        if s.kind is DraftSectionKind.FIXED:
            text = (s.text or "").strip()
        elif s.kind is DraftSectionKind.FACTS:
            text = _PLACEHOLDER.sub(lambda m: value(m[1]), (s.text or "").strip())
        elif s.kind is DraftSectionKind.LIST:
            assert s.source is not None
            lines = list(inputs.lists.get(s.source, ()))
            text = "\n".join(f"- {line}" for line in lines) or config.nothing_listed
            for number, line in enumerate(lines, 1):
                ref = f"list.{s.source}.{number}"
                facts[ref] = {"ref": ref, "value": line, "working": ""}
        sections.append(section_json(s, text))
    return Rendered(sections, list(facts.values()))


def fingerprint(
    template: LoadedTemplate, communications: LoadedCommunications, rendered: Rendered
) -> str:
    """Differs when the template, the settings or anything code put into the draft differs."""
    body = {
        "template": template.content_hash,
        "settings": communications.content_hash,
        "sections": [
            [s["id"], s["text"]]
            for s in rendered.sections
            if s["kind"] != DraftSectionKind.FREE.value
        ],
        "facts": rendered.facts,
    }
    return text_hash(json.dumps(body, sort_keys=True))


# --- reading the case ----------------------------------------------------------------------------


def money(value: Decimal) -> str:
    return f"{value:,.2f}"


def month_name(month: str) -> str:
    """``2026-08`` as ``August 2026``."""
    year, number = month.split("-")
    return f"{date(int(year), int(number), 1):%B %Y}"


async def outstanding_lines(
    session: AsyncSession, case_id: uuid.UUID, config: CommunicationsConfig
) -> list[str] | None:
    """The completeness checklist's outstanding items, each as listed there, with the months a
    statement item still lacks. ``None`` when completeness has not run."""
    view = await latest_view(session, case_id)
    if view is None:
        return None
    lines = []
    for item in view.items():
        if item.override is not None or item.status == "satisfied":
            continue
        line = f"{item.label}: {item.reason}"
        if item.missing_months:
            months = ", ".join(month_name(m) for m in item.missing_months)
            line = f"{line}. {config.missing_months_line.format(months=months)}"
        lines.append(line)
    return lines


async def load_inputs(
    session: AsyncSession, case_id: uuid.UUID, config: CommunicationsConfig
) -> DraftInputs:
    """What the case's stored results hold for a draft. Nothing is worked out here, and no word of
    the hardship letter is read: only its categories and their stated financial effect."""
    case = await session.get(Case, case_id)
    assert case is not None
    values: dict[str, str] = {
        "borrower_name": " and ".join(case.borrower_names or []),
        "case_ref": case.case_ref,
    }
    workings: dict[str, str] = {}
    lists: dict[str, list[str]] = {}

    record = await session.scalar(sa.select(LoanRecord).where(LoanRecord.case_id == case_id))
    if record is not None:
        values["investor"] = record.investor
        values["months_delinquent"] = str(record.months_delinquent)
        values["unpaid_balance"] = money(record.unpaid_balance)
        values["arrears"] = money(record.arrears_amount)
        values["monthly_payment"] = money(record.monthly_payment)

    view = await hardship_runs.latest(session, case_id)
    if view is not None and view.profile is not None:
        _hardship_values(view.profile, values)
    if view is not None:
        budget = await budget_runs.load_view(session, view.run)
        if budget is not None:
            basis = "stated"
            try:
                rules = await recommendation_runs.rule_set_for_case(session, case_id)
                basis = rules.config.settings.surplus_basis.value
            except recommendation_runs.RuleSetError:
                pass
            for name, calc in (
                ("monthly_surplus", budget.calc(f"surplus_{basis}")),
                ("gross_monthly_income", budget.calc("documented_gross_monthly_income")),
            ):
                if calc is not None:
                    values[name] = money(Decimal(calc.value))
                    workings[name] = calc.working

    outstanding = await outstanding_lines(session, case_id, config) or []
    lists["outstanding_items"] = outstanding
    review_items: list[str] = []
    run = await reports.latest_waterfall_run(session, case_id)
    if run is not None:
        waterfall = await reports.load_waterfall_view(session, run)
        lists["options"] = [
            f"{OPTION_NAMES[o.option.value]}: {o.status.value.replace('_', ' ')}"
            for o in waterfall.options
        ]
        lender = waterfall.lender_view
        if lender is not None:
            by_name = {c.name: c.working for c in waterfall.calculations.values()}
            for name, figure, calc_name in (
                ("foreclosure_loss", lender.foreclosure_loss, "foreclosure_loss"),
                ("modification_cost", lender.modification_cost, "modification_cost"),
                ("advantage", lender.advantage, "modification_advantage"),
            ):
                values[name] = money(Decimal(figure))
                workings[name] = by_name.get(calc_name, "")
        report = waterfall.report.report if waterfall.report else None
        if report is not None and report.source != ReportSource.SEEDED_SAMPLE:
            lists["compliance_points"] = _text_list(report.sections.get("compliance_points"))
            review_items = _text_list(report.sections.get("items_for_human_review"))
    lists["open_items"] = [*outstanding, *review_items]
    return DraftInputs(values, workings, lists)


def _hardship_values(profile: Any, values: dict[str, str]) -> None:
    labels = {c.key: c.label for c in hardship_runs.get_hardship_config().categories}
    reasons = []
    for item in [profile.primary_reason, *(profile.reasons or [])]:
        category = labels.get(item.get("category"), str(item.get("category")))
        effect = item.get("financial_effect") or "not stated"
        reasons.append(f"Reason: {category}. Financial effect: {effect}")
    values["hardship_reasons"] = "\n".join(reasons)
    effective = hardship.effective_values(profile)
    for name in ("duration", "intent"):
        value, confirmed = effective[name]
        stated = str(value or "not stated").replace("_", " ")
        values[f"hardship_{name}"] = stated if confirmed else f"{stated} (not confirmed)"


def _text_list(found: Any) -> list[str]:
    return [x for x in found or [] if isinstance(x, str) and x != "not available"]
