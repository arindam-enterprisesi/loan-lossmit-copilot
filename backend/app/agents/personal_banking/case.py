"""What the personal loan agents work from, all of it made by code.

* the dossier: the figures with their working, the rule results, declared against documented and
  the checks a person recorded (the agents never open a borrower's document);
* the findings: every rule not within policy, every difference and every check still to record;
* the policy library: the v0.9 lines, the Barbados addendum and the rate sheet, plus short
  summaries of the Barbados rules behind them (``config/credit_policy/barbados``), in a store of
  its own so none of it turns up in a mortgage search;
* the what-if tool: the same calculator and policy checks as the file, run on other loan terms
  (``loan_what_if``, a ``@tool`` built for the case's own inputs).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from app.agents.common.dossier import Dossier, Fact
from app.agents.common.findings import CodedFinding
from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolError, ToolOutput
from app.db.enums import ReviewPriority
from app.llm.checks import numbers_in
from app.llm.tasks import clean_text
from app.rag import meaning
from app.rag.config import personal_loan_rag_config
from app.rag.meaning import EmbeddingGateway, MeaningIndex
from app.rag.sources import Passage, Source, SourceError, parse_source, resolve_links
from app.rag.store import RagStore
from app.rag.vectors import MemoryVectorRepository, VectorRepository
from app.services.credit_policy import (
    DEFAULT_PACK_DIR,
    PolicyPack,
    get_pack,
    load_clauses,
    parameter_line,
    parameter_meaning,
)
from app.services.personal_loan import WITHIN, Figure, Inputs, evaluate, money
from app.services.pl_memo import PRIORITY, STATUS_WORDS
from app.services.pl_underwriting import Assessment
from app.services.report_writer import FindingDraft

log = logging.getLogger(__name__)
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
BARBADOS_DIR = DEFAULT_PACK_DIR / "barbados"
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


# --- research for the checks a person has not recorded -----------------------------------------

_CHECK_TOPICS = {
    "check.employer": "employer verification",
    "check.sanctions_aml": (
        "sanctions and AML checks (customer due diligence, politically exposed persons and "
        "record keeping)"
    ),
    "check.existing_exposure": "existing exposure",
}


def with_checks_task(
    tasks: list[dict[str, Any]], findings: list[CodedFinding]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Make sure every check not recorded yet has a policy lookup in round 1.

    The Supervisor is asked to cover them, but it has a few tasks to spend and sometimes splits or
    skips them. Code adds one lookup, beyond the usual limit, for the unrecorded checks no policy
    task covers, so the memo can cite the rule behind each check. Returns the tasks and the IDs of
    the findings the added task covers (empty when nothing was needed)."""
    covered = {f for t in tasks if t["agent"] == "guideline_researcher" for f in t["findings"]}
    missing = [f for f in findings if f.code.startswith("check.") and f.id not in covered]
    if not missing:
        return tasks, []
    topics = [
        _CHECK_TOPICS.get(f.code, f.code.removeprefix("check.").replace("_", " ")) for f in missing
    ]
    ask = (
        "What do the Barbados guidelines and the credit policy require for "
        + ", ".join(topics)
        + "?"
    )
    task = {"findings": [f.id for f in missing], "agent": "guideline_researcher", "ask": ask}
    return [*tasks, task], [f.id for f in missing]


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


def _described(p: Any) -> str:
    """A value with what it means in words, so a question worded differently still finds it."""
    line = parameter_line(p)
    meaning = parameter_meaning(p)
    return f"{meaning} ({line})" if meaning else line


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
    addendum: dict[str, list[Any]] = {}
    rates: list[str] = []
    for p in get_pack().parameters:
        if p.id.startswith("BB-"):
            addendum.setdefault("-".join(p.id.split("-")[:2]), []).append(p)
        elif p.id.startswith("RS-"):
            rates.append(_described(p))
    passages += [
        _passage(
            "bb-addendum",
            ref,
            found[0].key.replace("_", " "),
            "; ".join(_described(p) for p in found),
        )
        for ref, found in addendum.items()
    ]
    passages.append(_passage("bb-rates", "rate-sheet", "Interest rates", "; ".join(rates)))
    by_id = {p.id: p for p in passages}
    for source, found in barbados_sources():
        if source.id in sources:
            raise SourceError(f"barbados source id {source.id!r} is already in the policy library")
        sources[source.id] = source
        by_id.update({p.id: p for p in found})
    return RagStore(sources, resolve_links(by_id), personal_loan_rag_config())


async def prepare_policy_store(
    gateway: EmbeddingGateway | None = None, repository: VectorRepository | None = None
) -> str:
    """Switch on search by meaning for the policy library, held in this process.

    The vectors live in memory (``MemoryVectorRepository``), never in ``rag_chunks``, so none of
    this library reaches the mortgage search. Returns the state ("ready", "failed", ...) or
    "disabled" when ``rag.yaml`` says keyword search. Never raises: a failure leaves the keyword
    search, and the search record says why."""
    store = policy_store()
    if store.config.retrieval != "hybrid":
        return "disabled"
    index = store.meaning
    if isinstance(index, MeaningIndex) and index.state == "ready":
        return "ready"
    try:
        return await meaning.prepare(store, gateway, repository or MemoryVectorRepository())
    except Exception as exc:  # no embeddings section, no credentials: keywords will do
        log.warning("policy library: search by meaning not prepared: %s", type(exc).__name__)
        return "failed"


def barbados_sources(directory: Path = BARBADOS_DIR) -> list[tuple[Source, list[Passage]]]:
    """The Barbados regulatory summaries beside the credit policy pack.

    They sit in their own folder, not in ``data/sources``, so a mortgage or loss mitigation search
    never reads them. Each is a short paraphrase labelled illustrative (see its notice).
    """
    files = sorted(directory.glob("*.md")) if directory.is_dir() else []
    return [parse_source(f.read_text(encoding="utf-8"), name=f.name) for f in files]


# --- the what-if tool --------------------------------------------------------------------------


class LoanWhatIfArgs(BaseModel):
    amount: int | None = Field(
        default=None, gt=0, le=1_000_000, description="Loan amount to try, in whole BBD."
    )
    term_months: int | None = Field(default=None, gt=0, le=360, description="Term to try.")


def what_if_tool(inputs: Inputs, pack: PolicyPack) -> BaseTool:
    """``loan_what_if`` for this case: it reads the case's own inputs, so it is built per case."""

    @tool("loan_what_if", args_schema=LoanWhatIfArgs, response_format="content_and_artifact")
    async def loan_what_if(
        runtime: ToolRuntime[ToolContext], amount: int | None = None, term_months: int | None = None
    ) -> tuple[str, ToolOutput]:
        """
        Run the loan calculator and every policy check again with another amount, another term
        or both.

        It returns each figure with its working and a ref such as what_if.1.instalment. It changes
        nothing on the file. Use it to show how the figures move, never to pick terms. At least
        one of amount and term_months is required, and each call is one scenario.
        """
        ctx = runtime.context
        if amount is None and term_months is None:
            raise ToolError("give an amount, a term_months or both")
        changed = replace(
            inputs,
            amount=Decimal(amount) if amount is not None else inputs.amount,
            term_months=term_months or inputs.term_months,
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
        return text, ToolOutput(
            data={"scenario": number, "figures": figures},
            summary=f"scenario {number}: {amount} over {term_months} months",
            evidence_refs=tuple(refs.values()),
            numbers=frozenset(numbers),
        )

    return loan_what_if


@dataclass(frozen=True)
class PlCase:
    """What the sub-agents are handed besides the dossier."""

    findings: list[CodedFinding]
    dossier: Dossier
    what_if: BaseTool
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
