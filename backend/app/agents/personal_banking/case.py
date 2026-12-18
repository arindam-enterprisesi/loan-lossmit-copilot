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
import re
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
from app.services.personal_loan import (
    WITHIN,
    Evaluation,
    Figure,
    Inputs,
    evaluate,
    money,
    smallest_loan,
)
from app.services.pl_memo import PRIORITY, STATUS_WORDS
from app.services.pl_underwriting import (
    REVOLVING_CONDITION,
    SETTLE_CONDITION,
    Assessment,
    checks_named,
    increase_condition,
    topics_of,
)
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


# --- what a consolidation loan does to the borrower's debt -----------------------------------

DEBT_CHANGE = "consolidation.debts"


def debt_change(assessment: Assessment) -> tuple[str, str] | None:
    """(title, sentences) on the balance a consolidation loan pays off and whether total debt
    rises, made from the calculator's figures. None for any other loan."""
    evaluation, inputs = assessment.evaluation, assessment.facts.inputs
    paid = evaluation.figure("balance_paid_off")
    rise = evaluation.figure("total_debt_rise")
    if paid is None or rise is None or inputs.amount is None:
        return None
    if paid:
        first = (
            f"This loan of BBD {money(inputs.amount)} pays off BBD {money(paid)} of existing "
            f"balances; their payments of BBD {money(inputs.settled_payments)} a month stop."
        )
    else:
        first = "No existing debt is counted as paid off by this loan."
    if not rise:
        return "Debts paid off by this loan", f"{first} Total debt does not go up."
    sentences = [first, f"Total debt goes up by BBD {money(rise)}."]
    after = evaluation.figure("unsecured_exposure")
    if after is not None and inputs.unsecured_balance is not None:
        sentences.append(
            f"Unsecured borrowing goes from BBD {money(inputs.unsecured_balance)} "
            f"to BBD {money(after)}."
        )
    return "Total debt goes up with this loan", " ".join(sentences)


# Findings whose conditions code writes; the Writer's own are left out.
_CONSOLIDATION_CODES = ("R-CONSOLIDATION", DEBT_CHANGE)
_REVOLVING = ("credit_card", "overdraft")


def with_consolidation_conditions(
    drafted: list[dict[str, Any]], assessment: Assessment, findings: list[CodedFinding]
) -> list[tuple[str, str]]:
    """(text, priority) of the memo's suggested conditions. For a consolidation, code writes the
    policy's conditions in fixed words and drops the Writer's versions, which came back reworded
    on every run."""
    own = {f.id for f in findings if f.code in _CONSOLIDATION_CODES}
    if not own:
        return [(c["text"], c["priority"]) for c in drafted]
    texts = [SETTLE_CONDITION]
    if any(d["paid_off"] and d["kind"] in _REVOLVING for d in assessment.facts.debts):
        texts.append(REVOLVING_CONDITION)
    rise = assessment.evaluation.figure("total_debt_rise")
    if rise:
        texts.append(increase_condition(money(rise)))
    conditions = [(text, str(ReviewPriority.ATTENTION.value)) for text in texts]
    for c in drafted:
        ids = set(c.get("finding_ids") or [])
        only_consolidation = ids and ids <= own and not checks_named(c["text"])
        if not topics_of(c["text"]) and not only_consolidation:
            conditions.append((c["text"], c["priority"]))
    return conditions


# A sentence putting figures on how total debt changes: a debt word, a word of change and an
# amount, or a total "from" one amount "to" another. A sentence that only asks why debt goes up
# states no figure to get wrong, and monthly payments moving between amounts are not matched.
_DEBT_WORD = re.compile(r"\b(debt|borrowing|exposure|owed|owes)\b", re.IGNORECASE)
_CHANGE_WORD = re.compile(
    r"\b(ris(e|es|ing|en)|rose|increas(e|es|ed|ing)|go(es|ne)? up|grow(s|ing|n)?|more than)\b",
    re.IGNORECASE,
)
_TOTAL_MOVES = re.compile(
    r"\b(total debt|borrowing|exposure|owed)\b.*\bfrom BBD [\d,.]+.*\bto BBD", re.IGNORECASE
)


_AMOUNT = re.compile(r"\bBBD [\d,]+")


def _without_debt_change(text: str) -> str:
    return " ".join(
        s
        for s in re.split(r"(?<=[.!?])\s+", text)
        if not (
            _TOTAL_MOVES.search(s)
            or (_DEBT_WORD.search(s) and _CHANGE_WORD.search(s) and _AMOUNT.search(s))
        )
    )


def with_debt_change(narrative: dict[str, Any], findings: list[CodedFinding]) -> dict[str, Any]:
    """The narrative with code's own account of a consolidation first under what to review, and
    the Writer's sentences on how total debt changes taken out. The Writer has read a monthly
    payment as a balance, and what is left after a payoff as what was owed before, with real
    figures that pass the figure check, so this is never left to it."""
    found = next((f for f in findings if f.code == DEBT_CHANGE), None)
    if found is None:
        return narrative
    lists = {
        key: [t for t in map(_without_debt_change, narrative.get(key, [])) if t]
        for key in ("strengths", "points_to_review")
    }
    return {
        **narrative,
        "summary": _without_debt_change(narrative["summary"]),
        "strengths": lists["strengths"],
        "points_to_review": [found.draft.detail, *lists["points_to_review"]],
    }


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
    debts = debt_change(assessment)
    if debts is not None:
        title, detail = debts
        items.append(
            (
                ReviewPriority.ATTENTION,
                DEBT_CHANGE,
                FindingDraft(ReviewPriority.ATTENTION, title, detail, [calculation]),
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


def scenario_figures(result: Evaluation, changed: Inputs) -> dict[str, dict[str, str]]:
    """The figures of a what-if scenario with their working, and the checks not within policy."""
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
    return figures


# The figure each check that moves with the amount and the term is worked out from.
_LIMIT_FIGURE = {
    "R-DSR": "debt_service_ratio",
    "R-RESIDUAL": "residual_income",
    "R-EXPOSURE": "unsecured_exposure",
}


def no_loan_fits(
    findings: list[CodedFinding], inputs: Inputs, pack: PolicyPack
) -> dict[str, Any] | None:
    """A scenario, made by code, for when no amount or term brings a check within policy: the
    smallest loan the policy allows, on its longest term, still leaves it outside. None when some
    choice of amount or term could, so the what-if analyst's own tries stand alone."""
    limit = smallest_loan(pack, inputs)
    if limit is None or not limit.still_not_within:
        return None
    failing = {r.rule_id for r in limit.still_not_within}
    asked = [f.id for f in findings if f.code in failing]
    if not asked:
        return None
    figures = scenario_figures(limit.evaluation, limit.inputs)
    wanted = ["terms", "instalment", *(_LIMIT_FIGURE.get(r, "") for r in sorted(failing))]
    wanted.append("checks_not_within")
    terms = figures["terms"]["value"]
    sentences = " ".join(f"{r.title}: {r.detail}" for r in limit.still_not_within)
    check = "a check" if len(limit.still_not_within) == 1 else "checks"
    explanation = (
        f"Even the smallest loan the policy allows, BBD {terms}, still leaves {check} not within "
        f"policy. {sentences} No choice of amount or term changes that."
    )
    names = " and ".join(r.title.lower() for r in limit.still_not_within)
    sentence = (
        f"Even the smallest loan the policy allows, BBD {terms}, still leaves {names} not "
        "within policy; no choice of amount or term changes that."
    )
    return {
        "findings": asked,
        "label": "the smallest loan the policy allows, on its longest term",
        "explanation": clean_text(explanation),
        "sentence": clean_text(sentence),  # for the summary, if the Writer left it out
        "figures": [
            {
                "ref": f"what_if.limit.{name}",
                "value": clean_text(figures[name]["value"]),
                "working": clean_text(figures[name]["working"]),
            }
            for name in wanted
            if name in figures
        ],
    }


def with_no_loan_fits(narrative: dict[str, Any], scenario: dict[str, Any] | None) -> dict[str, Any]:
    """The memo's narrative with the summary saying that no loan fits, if the Writer left it out.
    The sentence is the code's own, so its figures are the calculator's."""
    if not scenario or "smallest loan" in narrative["summary"].lower():
        return narrative
    return {**narrative, "summary": f"{narrative['summary']} {scenario['sentence']}".strip()}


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
        figures = scenario_figures(result, changed)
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
    # Made by code when no amount or term brings a check within policy (see ``no_loan_fits``).
    no_loan_fits: dict[str, Any] | None = None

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
        no_loan_fits=no_loan_fits(findings, inputs, get_pack()),
    )
