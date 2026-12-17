"""The staff chat across all cases, the personal loan policy and the process guide. The model
chooses look-ups and words the answer; code runs them, does any counting, and then checks the
words: every figure, case reference, rule ID and guide section ID must come from a look-up, and
decision wording is removed. General background from the model carries a note saying it was not
checked. Nothing here writes to a case.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import sqlalchemy as sa
import yaml
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.scores import from_reasons
from app.db.enums import CaseStatus, EvaluationMode, FlagStatus, PipelineStage, RequestStatus
from app.db.models import (
    Application,
    ApplicationOutcome,
    CaseStatusChange,
    Document,
    ExtractionRun,
    Flag,
    InformationRequest,
    LoanRecord,
    PolicyEvaluation,
    Report,
    VerificationCheck,
)
from app.db.models import Field as DocumentField
from app.llm import tracing
from app.llm.checks import check_figures, decision_words, numbers_in
from app.llm.gateway import Gateway, get_gateway
from app.llm.routing import STANDARD, Tier, load_routing_config, route_question, routing_enabled
from app.llm.tasks import clean_text
from app.llm.types import Message, ToolCall, ToolResult, ToolSpec
from app.services import case_stages, lending_views, pl_underwriting
from app.services.case_status import BORROWER_LABEL
from app.services.credit_policy import library
from app.settings import get_settings

logger = logging.getLogger(__name__)

TASK = "portfolio_chat"
PROMPT = "portfolio-chat@4"
MAX_STEPS = 6
MAX_CALLS_PER_STEP = 5
LIST_LIMIT = 25
HISTORY_LIMIT = 20

OFF = "The chat needs a model, which is switched off in this setup."
FAILED = "The chat could not reach the model. Please try again."
NOTHING = "I could not put that answer together. Try asking it as a full question."
NOT_COVERED = "The process guide does not cover that."
UNCHECKED = "General background is not checked against your records or this system's process guide."
GUIDE = Path(__file__).with_name("process_guide.yaml")

LANES = {
    "information_missing": "Information missing",
    "outside_policy": "Outside policy",
    "exceptions_to_review": "Exceptions to review",
    "no_exceptions_found": "No exceptions found",
}
COPILOTS = {
    "mortgage_underwriting": "Mortgage underwriting",
    "loss_mitigation": "Mortgage loss mitigation",
    "personal_loan": "Personal loan",
}
_CASE_REF = re.compile(r"\b(?:LP|LM|PL)-\d+\b")
_LIST_MARKER = re.compile(r"^\s*\d{1,2}[.)]\s+", re.MULTILINE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_GENERAL = re.compile(r"^\s*In general:\s*", re.MULTILINE)  # how the prompt marks background
_EMPHASIS = re.compile(r"\*\*|^#{1,6}[ \t]+", re.MULTILINE)  # the screen shows plain text
# A section ID written after the full stop belongs to the sentence before it.
_TRAILING_ID = re.compile(r"([.!?])[ \t]*(\[GUIDE-[^\[\]]+\])")
_BRACKETED = re.compile(r"\[([^\[\]]+)\]")  # rule IDs: [BB-07] or [RS-01, RS-02]

Copilot = Literal["mortgage_underwriting", "loss_mitigation", "personal_loan"]

# Every status staff can see on a case.
STATUSES = ("Open", "Referred", "Started, not submitted", *BORROWER_LABEL.values())
WAITING = "Only cases waiting on the lender's team, counted as the dashboard counts them."


class ListCases(BaseModel):
    copilot: Copilot | None = None
    status: str | None = Field(default=None, description=f"One of: {' | '.join(STATUSES)}")
    lane: str | None = Field(
        default=None, description=f"A personal loan queue lane: {' | '.join(LANES.values())}"
    )
    waiting_on_us: bool = Field(default=False, description=WAITING)
    search: str | None = Field(default=None, description="Part of a borrower name or case ref.")


class CountCases(BaseModel):
    group_by: Literal["copilot", "status", "lane", "outcome"]
    copilot: Copilot | None = None
    waiting_on_us: bool = Field(default=False, description=WAITING)


class OneCase(BaseModel):
    case_ref: str = Field(description="For example PL-0001.")


class NoArguments(BaseModel):
    pass


class GuideTopic(BaseModel):
    topic: Literal["overview", "personal_banking", "mortgage_underwriting", "loss_mitigation"]


@dataclass
class Answer:
    text: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    calls: list[tuple[str, dict[str, Any], dict[str, Any]]] = field(default_factory=list)


Cite = Callable[[AsyncSession, Answer], Awaitable[list[dict[str, Any]]]]


# --- look-ups (read only) ------------------------------------------------------------------------


async def _cases(session: AsyncSession) -> list[dict[str, Any]]:
    items = await lending_views.staff_cases(session)  # drafts staff may not see are left out
    return [
        {
            "case_ref": i["case_ref"],
            "id": i["id"],
            "borrower": ", ".join(i["borrower_names"]) or i["title"],
            "copilot": lending_views.copilot_of(i),
            "status": i["status_label"],
            "waiting_on_us": i["status"] in lending_views.NEEDS_STAFF,
            "lane": LANES.get(i["lane"] or ""),
            "open_flags": i["open_flags"],
            "last_activity": i["last_activity_at"][:10],
        }
        for i in items
    ]


def _public(case: dict[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in case.items() if k != "id"}, "copilot": COPILOTS[case["copilot"]]}


class UnknownFilterError(ValueError):
    """A filter value that names nothing. Answering "no cases" to it would be false."""

    def __init__(self, what: str, known: tuple[str, ...]) -> None:
        super().__init__(f"unknown {what}")
        self.known = list(known)


def _known(what: str, value: str, known: tuple[str, ...]) -> str:
    wanted = value.strip().rstrip(".").lower().replace("_", " ")
    for label in known:
        if label.lower() == wanted:
            return label
    raise UnknownFilterError(what, known)


async def _list_cases(session: AsyncSession, args: ListCases) -> dict[str, Any]:
    rows = await _cases(session)
    if args.copilot:
        rows = [r for r in rows if r["copilot"] == args.copilot]
    if args.waiting_on_us:
        rows = [r for r in rows if r["waiting_on_us"]]
    if args.status:
        status = _known("status", args.status, STATUSES)
        rows = [r for r in rows if r["status"] == status]
    if args.lane:
        lane = _known("lane", args.lane, tuple(LANES.values()))
        rows = [r for r in rows if r["lane"] == lane]
    if args.search:
        needle = args.search.strip().lower()
        rows = [r for r in rows if needle in f"{r['case_ref']} {r['borrower']}".lower()]
    return {
        "total": len(rows),
        "shown": min(len(rows), LIST_LIMIT),
        "cases": [_public(r) for r in rows[:LIST_LIMIT]],
    }


async def _count_cases(session: AsyncSession, args: CountCases) -> dict[str, Any]:
    rows = await _cases(session)
    if args.copilot:
        rows = [r for r in rows if r["copilot"] == args.copilot]
    if args.waiting_on_us:
        rows = [r for r in rows if r["waiting_on_us"]]
    counts: dict[str, int] = {}
    if args.group_by == "outcome":
        ids = [uuid.UUID(r["id"]) for r in rows]
        found = await session.execute(
            sa.select(ApplicationOutcome.outcome, sa.func.count())
            .where(ApplicationOutcome.case_id.in_(ids))
            .group_by(ApplicationOutcome.outcome)
        )
        counts = {outcome.value: n for outcome, n in found.all()}
    else:
        for row in rows:
            value = row[args.group_by]
            if value is None:
                continue
            key = COPILOTS[value] if args.group_by == "copilot" else str(value)
            counts[key] = counts.get(key, 0) + 1
    return {"group_by": args.group_by, "cases_counted": len(rows), "counts": counts}


async def _find(session: AsyncSession, case_ref: str) -> dict[str, Any] | None:
    wanted = case_ref.strip().upper()
    return next((c for c in await _cases(session) if c["case_ref"] == wanted), None)


def _figure(figure: dict[str, Any]) -> dict[str, Any]:
    value = figure["value"]
    if figure.get("unit") == "ratio":
        value = f"{Decimal(value) * 100:.2f}%"
    return {"name": figure["name"], "value": value, "working": figure.get("working")}


async def _case_summary(session: AsyncSession, args: OneCase) -> dict[str, Any]:
    case = await _find(session, args.case_ref)
    if case is None:
        return {"found": False, "case_ref": args.case_ref}
    case_id = uuid.UUID(case["id"])
    out: dict[str, Any] = {"found": True, "case": _public(case)}

    application = await session.scalar(sa.select(Application).where(Application.case_id == case_id))
    if application is not None and application.amount is not None:
        out["requested"] = {
            "amount": f"{application.amount:.2f}",
            "currency": application.currency_code,
            "term_months": application.term_months,
            "purpose": application.purpose,
        }
    evaluation = await session.scalar(
        sa.select(PolicyEvaluation)
        .where(PolicyEvaluation.case_id == case_id, PolicyEvaluation.mode == EvaluationMode.LIVE)
        .order_by(PolicyEvaluation.created_at.desc())
        .limit(1)
    )
    if evaluation is not None:
        out["affordability_figures"] = [_figure(f) for f in evaluation.figures]
        out["rules_not_within_policy"] = [
            {k: r[k] for k in ("rule_id", "title", "status", "detail", "clause")}
            for r in evaluation.results
            if r["status"] != "within"
        ]
    checks = await session.scalars(
        sa.select(VerificationCheck).where(VerificationCheck.case_id == case_id)
    )
    out["recorded_checks"] = [{"kind": c.kind.value, "result": c.result.value} for c in checks]
    out["exceptions"] = [
        {"rule_id": e.rule_id, "status": e.status.value, "reason": e.reason}
        for e in await pl_underwriting.exceptions_of(session, case_id)
    ]
    out["revised_terms"] = [
        {"amount": f"{p.amount:.2f}", "term_months": p.term_months, "status": p.status.value}
        for p in await pl_underwriting.proposals_of(session, case_id)
    ]
    out["waiting_on_borrower_for"] = await session.scalar(
        sa.select(InformationRequest.message).where(
            InformationRequest.case_id == case_id,
            InformationRequest.status == RequestStatus.OPEN,
        )
    )
    out["recorded_outcomes"] = [
        {"outcome": o.outcome.value, "reasons": o.reasons, "date": o.created_at.date().isoformat()}
        for o in await pl_underwriting.outcomes_of(session, case_id)
    ]
    report = await session.scalar(
        sa.select(Report)
        .where(Report.case_id == case_id)
        .order_by(Report.created_at.desc())
        .limit(1)
    )
    if report is not None:
        out["latest_report"] = {
            "kind": report.kind.value,
            "version": report.version,
            "status": report.status.value,
        }
    record = await session.scalar(sa.select(LoanRecord).where(LoanRecord.case_id == case_id))
    if record is not None:
        out["loan_record"] = {
            "investor": record.investor,
            "monthly_payment": f"{record.monthly_payment:.2f}",
            "months_delinquent": record.months_delinquent,
            "arrears_amount": f"{record.arrears_amount:.2f}",
        }
    flags = await session.scalars(
        sa.select(Flag).where(Flag.case_id == case_id, Flag.status == FlagStatus.OPEN).limit(30)
    )
    out["open_flags"] = [
        {"code": f.code, "severity": f.severity.value, "message": f.message} for f in flags
    ]
    return out


async def _case_documents(session: AsyncSession, args: OneCase) -> dict[str, Any]:
    case = await _find(session, args.case_ref)
    if case is None:
        return {"found": False, "case_ref": args.case_ref}
    case_id = uuid.UUID(case["id"])
    documents = list(
        await session.scalars(
            sa.select(Document).where(Document.case_id == case_id).order_by(Document.created_at)
        )
    )
    values = await session.execute(
        sa.select(DocumentField.document_id, DocumentField)
        .join(ExtractionRun, ExtractionRun.id == DocumentField.run_id)
        .where(ExtractionRun.active, DocumentField.document_id.in_([d.id for d in documents]))
        .order_by(DocumentField.name)
        .limit(150)
    )
    by_document: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for document_id, value in values.all():
        by_document.setdefault(document_id, []).append(
            {
                "name": value.name,
                "value": value.normalized_value or value.value,
                "certainty": value.certainty.value,
                "review": value.review_status.value,
            }
        )
    return {
        "found": True,
        "case_ref": case["case_ref"],
        "documents": [
            {
                "file_name": d.file_name,
                "type": str(d.doc_type or d.declared_type or "unknown"),
                "status": d.status.value,
                "values": by_document.get(d.id, []),
            }
            for d in documents
        ],
    }


def _status_name(value: str) -> str:
    """A stored case status as staff read it."""
    try:
        return "Open" if value == CaseStatus.OPEN else BORROWER_LABEL[CaseStatus(value)]
    except ValueError:
        return value.replace("_", " ").capitalize()


def _links() -> list[dict[str, str]]:
    """The pipeline's arrows: each stage to the stage that rests on it, without the arrows that
    another path already implies (intake, documents and hardship first; budget and confirmation
    before the rules; then research and the report)."""
    stages = case_stages.STAGES
    edges = {(a, b) for b, rests_on in case_stages.RESTS_ON.items() for a in rests_on}
    edges |= {(a, b) for a, b in itertools.pairwise(stages) if b not in case_stages.RESTS_ON}

    def reaches(
        a: PipelineStage, b: PipelineStage, skip: tuple[PipelineStage, PipelineStage]
    ) -> bool:
        stack, seen = [a], {a}
        while stack:
            here = stack.pop()
            for x, y in edges:
                if x == here and (x, y) != skip and y not in seen:
                    if y == b:
                        return True
                    seen.add(y)
                    stack.append(y)
        return False

    kept = [e for e in edges if not reaches(e[0], e[1], e)]
    kept.sort(key=lambda e: (stages.index(e[0]), stages.index(e[1])))
    return [{"from": a.value, "to": b.value} for a, b in kept]


async def _case_pipeline(session: AsyncSession, args: OneCase) -> dict[str, Any]:
    case = await _find(session, args.case_ref)
    if case is None:
        return {"found": False, "case_ref": args.case_ref}
    out: dict[str, Any] = {"found": True, "case_ref": case["case_ref"], "has_pipeline": False}
    if case["copilot"] != "loss_mitigation":
        out["note"] = "Only mortgage loss mitigation cases go through the pipeline."
        return out
    states = await case_stages.load_states(session, uuid.UUID(case["id"]))
    out["has_pipeline"] = True
    out["stages"] = [
        {
            "stage": s.stage.value,
            "name": case_stages.STAGE_NAMES[s.stage],
            "status": s.status,
            "reason": s.reason if s.status in ("waiting", "blocked", "failed") else None,
        }
        for s in states
    ]
    out["links"] = _links()
    return out


async def _case_history(session: AsyncSession, args: OneCase) -> dict[str, Any]:
    case = await _find(session, args.case_ref)
    if case is None:
        return {"found": False, "case_ref": args.case_ref}
    changes = await session.scalars(
        sa.select(CaseStatusChange)
        .where(CaseStatusChange.case_id == uuid.UUID(case["id"]))
        .order_by(CaseStatusChange.created_at.desc())
        .limit(HISTORY_LIMIT)
    )
    return {
        "found": True,
        "case_ref": case["case_ref"],
        "changes": [
            {
                "date": c.created_at.date().isoformat(),
                "from": _status_name(c.from_status),
                "to": _status_name(c.to_status),
                "reason": c.reason,
                "by": "the system" if c.actor_id is None else "a team member",
            }
            for c in changes
        ],
    }


async def _loan_policy(session: AsyncSession, args: NoArguments) -> dict[str, Any]:
    entries = library(datetime.now(UTC).date())
    return {"rules": [{"id": key, **entry} for key, entry in entries.items()]}


@lru_cache
def guide() -> dict[str, dict[str, Any]]:
    """The process guide's sections by ID, each as a citation of it is shown."""
    data = yaml.safe_load(GUIDE.read_text(encoding="utf-8"))
    source = f"Process guide {data['version']}, {data['label']}"
    return {s["id"]: {**s, "source": source} for s in data["sections"]}


async def _process_guide(session: AsyncSession, args: GuideTopic) -> dict[str, Any]:
    return {
        "sections": [
            {"id": key, "title": s["title"], "lines": s["lines"]}
            for key, s in guide().items()
            if s["topic"] == args.topic
        ]
    }


def cited(text: str) -> list[str]:
    """The rule IDs written in square brackets."""
    return list(
        dict.fromkeys(ref.strip() for group in _BRACKETED.findall(text) for ref in group.split(","))
    )


Runner = Callable[[AsyncSession, Any], Awaitable[dict[str, Any]]]
TOOLS: dict[str, tuple[str, type[BaseModel], Runner]] = {
    "list_cases": ("List or search cases, newest activity first.", ListCases, _list_cases),
    "count_cases": ("Count cases by copilot, status, lane or outcome.", CountCases, _count_cases),
    "case_summary": (
        "One case: terms, figures, rules not within policy, checks, outcomes, flags.",
        OneCase,
        _case_summary,
    ),
    "case_documents": (
        "One case's documents and the values read from them.",
        OneCase,
        _case_documents,
    ),
    "case_pipeline": (
        "One mortgage loss mitigation case's pipeline: each stage and where it stands.",
        OneCase,
        _case_pipeline,
    ),
    "case_history": (
        "One case's status changes over time, newest first, each with its date and reason.",
        OneCase,
        _case_history,
    ),
    "loan_policy": (
        "The whole Barbados personal loan policy: every limit and rate, and the quoted clauses, "
        "each with its ID. Use it for any question about the rules.",
        NoArguments,
        _loan_policy,
    ),
    "process_guide": (
        "How the processes in this system work, step by step, in sections each with an ID. "
        "Topics: overview (the three copilots, document reading), personal_banking (personal "
        "loans), mortgage_underwriting, loss_mitigation (also what each option is).",
        GuideTopic,
        _process_guide,
    ),
}


Tools = dict[str, tuple[str, type[BaseModel], Runner]]


async def _run_tool(
    session: AsyncSession, call: ToolCall, tools: Tools = TOOLS
) -> tuple[dict[str, Any], bool]:
    if call.name not in tools:
        return {"error": f"unknown tool {call.name}"}, True
    _, args_model, runner = tools[call.name]
    try:
        args = args_model.model_validate(call.arguments)
    except ValidationError:
        return {"error": "the arguments are not valid for this tool"}, True
    try:
        return await runner(session, args), False
    except UnknownFilterError as exc:
        return {"error": str(exc), "known": exc.known}, True


# --- checking the words --------------------------------------------------------------------------


def plain_text(text: str) -> str:
    """The model's words without markdown, each section ID inside its sentence."""
    return _TRAILING_ID.sub(r" \2\1", _EMPHASIS.sub("", text)).strip()


def _unsupported(sentence: str) -> bool:
    """A statement in a process answer that rests on no guide section. Headings and lead-ins do not
    end in a full stop."""
    said = sentence.strip()
    return (
        said.endswith(".")
        and said != NOT_COVERED
        and "Guideline assistant" not in said
        and not any(ref.startswith("GUIDE-") for ref in cited(said))
    )


def _sentences(line: str) -> tuple[str, list[str]]:
    """A line as its list or background marker, and its sentences."""
    # A background paragraph stays marked even when its first sentence is removed.
    marker = _LIST_MARKER.match(line) or _GENERAL.match(line)
    prefix = marker.group(0) if marker else ""
    return prefix, _SENTENCE.split(line[len(prefix) :])


def problems(text: str, evidence: str, *, cite_all: bool = False) -> list[str]:
    """What is wrong with ``text`` given the evidence it may draw on. ``cite_all``: the answer is
    from the process guide, so every statement outside general background names its section."""
    found = [f"decision wording: {w}" for w in decision_words(text)]
    if cite_all:
        found += [
            f"a sentence with no section ID: {sentence}"
            for line in text.splitlines()
            if not _GENERAL.match(line)
            for sentence in _sentences(line)[1]
            if _unsupported(sentence)
        ]
    plain = _CASE_REF.sub(" ", _LIST_MARKER.sub("", text))
    found += [
        f"a figure that was not looked up: {n}" for n in check_figures(plain, numbers_in(evidence))
    ]
    known = set(_CASE_REF.findall(evidence))
    found += [
        f"a case that was not looked up: {ref}"
        for ref in dict.fromkeys(_CASE_REF.findall(text))
        if ref not in known
    ]
    found += [
        f"a rule that was not looked up: {ref}"
        for ref in cited(text)
        if f'"id": "{ref}"' not in evidence
    ]
    return found


def cleaned(text: str, evidence: str, *, cite_all: bool = False) -> str:
    """The answer without the sentences that fail the checks."""
    lines: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            lines.append("")  # keeps the paragraphs apart
            continue
        prefix, sentences = _sentences(line)
        needs_id = cite_all and not _GENERAL.match(line)
        kept = [
            s for s in sentences if not problems(s, evidence) and not (needs_id and _unsupported(s))
        ]
        if joined := " ".join(kept).strip():
            lines.append(prefix + joined)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def from_guide(answer: Answer) -> bool:
    """Whether the process guide is all this answer was looked up from."""
    return bool(answer.calls) and all(name == "process_guide" for name, _, _ in answer.calls)


def guide_words(answer: Answer) -> str:
    """The fetched sections in the guide's own words, one paragraph each: what is shown when
    nothing the model wrote survives the checks."""
    sections = guide()
    fetched = dict.fromkeys(
        found["id"]
        for name, _, result in answer.calls
        if name == "process_guide"
        for found in result.get("sections", [])
    )
    return "\n\n".join(
        " ".join(
            f"{sentence[:-1]} [{key}]."
            for line in sections[key]["lines"]
            for sentence in _SENTENCE.split(line)
        )
        for key in fetched
        if key in sections
    )


# --- the loop ------------------------------------------------------------------------------------


async def ask(
    session: AsyncSession,
    question: str,
    earlier: str,
    *,
    gateway: Gateway | None = None,
    tools: Tools | None = None,
    task: str = TASK,
    prompt: str = PROMPT,
    cite: Cite | None = None,
) -> Answer:
    """One answer. The policy lab passes its own look-ups, prompt and citations; the loop and
    the checks on the words are the same."""
    found: list[str] = []  # what the checks found in the model's words
    with tracing.work_span(f"work.{task}", metadata={}) as work:
        answer = await _answer(
            session,
            question,
            earlier,
            gateway=gateway,
            tools=tools,
            task=task,
            prompt=prompt,
            cite=cite,
            found=found,
        )
        work.score(from_reasons(found, failed=answer.text == FAILED))
    return answer


async def _answer(
    session: AsyncSession,
    question: str,
    earlier: str,
    *,
    gateway: Gateway | None,
    tools: Tools | None,
    task: str,
    prompt: str,
    cite: Cite | None,
    found: list[str],
) -> Answer:
    if gateway is None:
        if get_settings().pipeline_llm == "fake":
            return Answer(OFF)
        gateway = get_gateway()
    tools = TOOLS if tools is None else tools
    specs = [
        ToolSpec.from_model(name, description, model)
        for name, (description, model, _) in tools.items()
    ]
    variables = {
        "today": datetime.now(UTC).date().isoformat(),
        # Typed text and stored messages cannot close the tags the prompt wraps them in.
        "earlier": "\n".join(map(clean_text, earlier.splitlines())) or "none",
        "question": clean_text(question),
    }
    answer = Answer("")
    history: list[Message] = []
    looked_up = [question, earlier, variables["today"]]
    corrected = False
    tier: Tier | None = None  # chosen once per question; every step of the loop uses it
    if routing_enabled() and task in load_routing_config().assistants.tasks:
        tier = (await asyncio.to_thread(route_question, question, earlier)).tier
    try:
        for _ in range(MAX_STEPS):
            turn = await gateway.step(task, prompt, variables, specs, history=history, tier=tier)
            if turn.tool_calls:
                results = []
                for index, call in enumerate(turn.tool_calls):
                    if index >= MAX_CALLS_PER_STEP:
                        results.append(
                            ToolResult(call.id, "too many calls in one turn", is_error=True)
                        )
                        continue
                    output, failed = await _run_tool(session, call, tools)
                    content = json.dumps(output, default=str)
                    looked_up.append(content)
                    answer.calls.append((call.name, call.arguments, output))
                    results.append(ToolResult(call.id, content, is_error=failed))
                history = turn.extend(history, results)
                continue
            answer.text = plain_text(turn.text)
            wrong = problems(answer.text, "\n".join(looked_up), cite_all=from_guide(answer))
            found += wrong
            if not wrong or corrected:
                break
            corrected = True
            tier = STANDARD if tier else None  # a rewrite is hard work
            history = [
                *turn.extend(history, []),
                Message("user", "Rewrite the answer without these problems:\n" + "\n".join(wrong)),
            ]
    except Exception as exc:  # never fail the screen because a model failed
        logger.warning("chat failed: %s", type(exc).__name__)
        return Answer(FAILED, calls=answer.calls)
    evidence = "\n".join(looked_up)
    cite_all = from_guide(answer)
    if wrong := problems(answer.text, evidence, cite_all=cite_all):
        # The kind of problem only: logs never hold the words of an answer.
        kinds = sorted({w.split(":")[0] for w in wrong})
        logger.warning("chat removed sentences: %s", ", ".join(kinds))
        answer.text = cleaned(answer.text, evidence, cite_all=cite_all)
    # A guide was fetched but no statement is left: its own words are safe to show.
    if not re.search(r"[.!?]", answer.text) and (words := guide_words(answer)):
        logger.warning("chat showed the guide's own words")
        answer.text = words
    answer.text = answer.text or NOTHING
    # The policy lab shares this loop; only the staff chat may add background of its own.
    background = _GENERAL.search(answer.text) or not answer.calls
    if task == TASK and background and answer.text != NOTHING and UNCHECKED not in answer.text:
        answer.text += f"\n\n{UNCHECKED}"
    answer.citations = await (cite or _citations)(session, answer)
    return answer


async def case_ids(session: AsyncSession) -> dict[str, str]:
    """Case reference to case ID, for the cases staff may see. A card uses it to link to a case."""
    return {c["case_ref"]: c["id"] for c in await _cases(session)}


async def _citations(session: AsyncSession, answer: Answer) -> list[dict[str, Any]]:
    ids = await case_ids(session)
    citations: list[dict[str, Any]] = [
        {"type": "case", "case_ref": ref, "id": ids[ref]}
        for ref in dict.fromkeys(_CASE_REF.findall(answer.text))
        if ref in ids
    ]
    if any(name == "loan_policy" for name, _, _ in answer.calls):
        rules = library(datetime.now(UTC).date())
        citations += [
            {"type": "policy", "id": ref, **rules[ref]}
            for ref in cited(answer.text)
            if ref in rules
        ]
    if any(name == "process_guide" for name, _, _ in answer.calls):
        sections = guide()
        citations += [
            {
                "type": "guide",
                "id": ref,
                "title": sections[ref]["title"],
                "source": sections[ref]["source"],
                "lines": sections[ref]["lines"],
            }
            for ref in cited(answer.text)
            if ref in sections
        ]
    return citations
