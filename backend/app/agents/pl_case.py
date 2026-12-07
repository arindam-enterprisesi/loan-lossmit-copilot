"""What the personal loan agents work from, all of it made by code.

* the dossier: the figures with their working, the rule results, declared against documented and
  the checks a person recorded (the agents never open a borrower's document);
* the findings: every rule not within policy, every difference and every check still to record;
* the policy library: the v0.9 lines, the Barbados addendum and the rate sheet, in a store of its
  own so none of it turns up in a mortgage search;
* the what-if tool: the same calculator and policy checks as the file, run on other loan terms.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, Field

from app.agents.dossier import Dossier, Fact
from app.agents.findings import CodedFinding
from app.agents.tools.base import Tool, ToolContext, ToolError, ToolOutput
from app.db.enums import ReviewPriority
from app.llm.checks import numbers_in
from app.llm.tasks import clean_text
from app.rag.config import get_rag_config
from app.rag.sources import Passage, Source
from app.rag.store import RagStore
from app.services.credit_policy import PolicyPack, get_pack, load_clauses, parameter_line
from app.services.personal_loan import WITHIN, Figure, Inputs, evaluate, money
from app.services.pl_memo import PRIORITY, STATUS_WORDS
from app.services.pl_underwriting import Assessment
from app.services.report_writer import FindingDraft

_ORDER = {ReviewPriority.SIGNIFICANT: 0, ReviewPriority.ATTENTION: 1, ReviewPriority.INFORMATION: 2}
WHAT_IF_FIGURES = (
    "annual_rate",
    "instalment",
    "total_repayable",
    "debt_service_ratio",
    "residual_income",
    "unsecured_exposure",
    "debt_payments_counted",
)
CHECK_NAMES = {
    "employer": "employer",
    "sanctions_aml": "sanctions and AML",
    "existing_exposure": "existing exposure",
    "other_income": "other income",
}


def shown(figure: Figure) -> str:
    """A figure as a person reads it. A ratio is stored as a fraction."""
    if figure.unit == "ratio":
        return f"{(figure.value * 100).quantize(Decimal('0.01'))}%"
    if figure.unit == "percent":
        return f"{figure.value}%"
    if figure.unit == "bbd":
        return money(figure.value)
    return str(figure.value)


def build_dossier(
    case_id: uuid.UUID, case_ref: str, borrower: str, assessment: Assessment
) -> Dossier:
    dossier = Dossier(case_id=case_id, case_ref=case_ref, pillar="underwriting", borrower=borrower)
    inputs = assessment.facts.inputs
    evaluation_id = str(assessment.row.id)
    if inputs.amount is not None:
        dossier.facts.append(Fact("terms.amount", "Amount asked for, BBD", money(inputs.amount)))
    if inputs.term_months:
        dossier.facts.append(Fact("terms.term", "Term asked for", f"{inputs.term_months} months"))
    if inputs.purpose:
        dossier.facts.append(Fact("terms.purpose", "Purpose", inputs.purpose.replace("_", " ")))
    for f in assessment.evaluation.figures:
        dossier.facts.append(
            Fact(
                ref=f"pl.{f.name}",
                label=f.name.replace("_", " "),
                value=shown(f),
                working=f.working,
                evidence={"type": "calculation", "name": f.name, "id": evaluation_id},
            )
        )
    for r in assessment.evaluation.results:
        dossier.facts.append(
            Fact(
                ref=f"rule.{r.rule_id}",
                label=r.title,
                value=f"{STATUS_WORDS[r.status]}. {r.detail}",
                evidence={"type": "rule", "id": r.rule_id, "clause": r.clause},
            )
        )
    for c in assessment.facts.comparisons:
        dossier.facts.append(
            Fact(
                ref=f"compare.{c['key']}",
                label=f"{c['label']}: declared against documented",
                value=f"declared {c['declared']}, documented {c['documented']} ({c['status']})",
                evidence={"type": "rule", "id": f"compare.{c['key']}"},
            )
        )
    for kind, result in inputs.checks:
        dossier.facts.append(
            Fact(
                f"check.{kind}",
                f"{CHECK_NAMES.get(kind, kind)} check recorded by a person",
                str(result).replace("_", " "),
            )
        )
    return dossier


def build_findings(assessment: Assessment) -> list[CodedFinding]:
    evaluation_id = str(assessment.row.id)
    calculation = {"type": "calculation", "id": evaluation_id}
    items: list[tuple[ReviewPriority, str, FindingDraft]] = []
    for r in assessment.evaluation.results:
        if r.status == WITHIN:
            continue
        priority = PRIORITY[r.status]
        evidence = [{"type": "rule", "id": r.rule_id, "clause": r.clause}, calculation]
        title = f"{r.title}: {STATUS_WORDS[r.status]}"
        items.append((priority, r.rule_id, FindingDraft(priority, title, r.detail, evidence)))
    for c in assessment.facts.comparisons:
        if c["status"] != "differs":
            continue
        code = f"compare.{c['key']}"
        items.append(
            (
                ReviewPriority.ATTENTION,
                code,
                FindingDraft(
                    ReviewPriority.ATTENTION,
                    f"{c['label']}: declared and documented differ",
                    f"Declared {c['declared']}, documented {c['documented']}.",
                    [{"type": "rule", "id": code}, calculation],
                ),
            )
        )
    for kind in assessment.evaluation.pending_checks:
        name = CHECK_NAMES.get(kind, kind)
        items.append(
            (
                ReviewPriority.ATTENTION,
                f"check.{kind}",
                FindingDraft(
                    ReviewPriority.ATTENTION,
                    f"The {name} check is not recorded yet",
                    "A person records this check on the file.",
                    [{"type": "rule", "id": f"check.{kind}"}],
                ),
            )
        )
    items.sort(key=lambda item: _ORDER[item[0]])
    return [CodedFinding(f"F{n}", code, draft, code) for n, (_, code, draft) in enumerate(items, 1)]


# --- the policy library ------------------------------------------------------------------------


def _source(source_id: str, title: str) -> Source:
    return Source(
        id=source_id,
        title=title,
        kind="lender_overlay",  # one of the kinds the search tools read as "guidelines"
        label="illustrative",
        version=None,
        publisher=None,
        url=None,
        notice="A draft template and illustrative values, not official policy.",
    )


def _passage(source_id: str, section: str, heading: str, text: str) -> Passage:
    return Passage(f"{source_id}.{section}", source_id, section, heading, text)


@lru_cache
def policy_store() -> RagStore:
    sources = {
        s.id: s
        for s in (
            _source("cp-v09", "Retail Credit Policy v0.9 (draft template)"),
            _source("bb-addendum", "Barbados personal loan addendum"),
            _source("bb-rates", "Barbados personal loan rate sheet"),
        )
    }
    passages = [
        _passage(
            "cp-v09",
            clause.ref.removeprefix("v0.9 ").replace(" ", "-"),
            clause.heading,
            " ".join(clause.lines),
        )
        for clause in load_clauses().clauses
    ]
    addendum: dict[str, list[str]] = {}
    rates: list[str] = []
    for p in get_pack().parameters:
        if p.id.startswith("BB-"):
            addendum.setdefault("-".join(p.id.split("-")[:2]), []).append(parameter_line(p))
        elif p.id.startswith("RS-"):
            rates.append(parameter_line(p))
    passages += [
        _passage("bb-addendum", ref, lines[0].split(":")[0], "; ".join(lines))
        for ref, lines in addendum.items()
    ]
    passages.append(_passage("bb-rates", "rate-sheet", "Interest rates", "; ".join(rates)))
    return RagStore(sources, {p.id: p for p in passages}, get_rag_config())


# --- the what-if tool --------------------------------------------------------------------------


class LoanWhatIfArgs(BaseModel):
    amount: int | None = Field(
        default=None, gt=0, le=1_000_000, description="Loan amount to try, in whole BBD."
    )
    term_months: int | None = Field(default=None, gt=0, le=360, description="Term to try.")


def what_if_tool(inputs: Inputs, pack: PolicyPack) -> Tool:
    async def run(ctx: ToolContext, args: LoanWhatIfArgs) -> ToolOutput:
        if args.amount is None and args.term_months is None:
            raise ToolError("give an amount, a term_months or both")
        changed = replace(
            inputs,
            amount=Decimal(args.amount) if args.amount is not None else inputs.amount,
            term_months=args.term_months or inputs.term_months,
        )
        result = evaluate(pack, changed)
        number = next(ctx.scenario_numbers)
        figures: dict[str, dict[str, str]] = {
            f.name: {"value": shown(f), "working": f.working, "unit": f.unit}
            for f in result.figures
            if f.name in WHAT_IF_FIGURES
        }
        if changed.amount is not None and changed.term_months:
            figures["terms"] = {
                "value": f"{money(changed.amount)} over {changed.term_months} months",
                "working": "the terms tried",
                "unit": "text",
            }
        outside = [f"{r.title} ({STATUS_WORDS[r.status]})" for r in result.results
                   if r.status != WITHIN]  # fmt: skip
        figures["checks_not_within"] = {
            "value": "; ".join(outside) or "none",
            "working": "every policy check run again on these terms",
            "unit": "status",
        }
        refs = {name: f"what_if.{number}.{name}" for name in figures}
        text = "\n".join(
            clean_text(f"{refs[name]} | {f['value']} | {f['working']}")
            for name, f in figures.items()
        )
        numbers = numbers_in(
            *(part for f in figures.values() for part in (f["value"], f["working"]))
        )
        return ToolOutput(
            text=text,
            data={"scenario": number, "figures": figures},
            summary=f"scenario {number}: {args.amount} over {args.term_months} months",
            evidence_refs=tuple(refs.values()),
            numbers=frozenset(numbers),
        )

    return Tool(
        "loan_what_if",
        "Run the loan calculator and every policy check again with another amount, another term "
        "or both. It returns each figure with its working and a ref such as what_if.1.instalment. "
        "It changes nothing on the file. Use it to show how the figures move, never to pick terms.",
        LoanWhatIfArgs,
        run,
    )


@dataclass(frozen=True)
class PlCase:
    """What the sub-agents are handed besides the dossier."""

    findings: list[CodedFinding]
    dossier: Dossier
    what_if: Tool
    sections: str  # the policy library's passage IDs and headings

    def slice(self, wanted: list[str]) -> str:
        """The findings a task is for, and the figures of the file."""
        lines: list[str] = []
        for f in self.findings:
            if f.id not in wanted:
                continue
            lines.append(clean_text(f"{f.id} | {f.draft.priority.value} | {f.draft.title}"))
            lines.append(clean_text(f"- {f.draft.detail}"))
            clause = f.draft.evidence[0].get("clause")
            if clause:
                lines.append(clean_text(f"- the check cites: {clause}"))
        lines += [
            clean_text(f"- {fact.ref} | {fact.value} | {fact.working}")
            for fact in self.dossier.facts
            if fact.ref.startswith(("pl.", "terms."))
        ]
        return "\n".join(lines)


def build_case(dossier: Dossier, findings: list[CodedFinding], inputs: Inputs) -> PlCase:
    store = policy_store()
    sections: list[Any] = []
    for passage_id in store.passage_ids():
        found = store.passage(passage_id)
        assert found is not None
        sections.append(clean_text(f"- {passage_id} | {found.heading}"))
    return PlCase(
        findings=findings,
        dossier=dossier,
        what_if=what_if_tool(inputs, get_pack()),
        sections="\n".join(sections),
    )
