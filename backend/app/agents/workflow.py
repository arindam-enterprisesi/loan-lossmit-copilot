"""What each agent does, shared by the underwriting copilot and the LM recommendation.

    Researcher -> Writer -> Critic (code checks, then a reading check)
                    ^          |
                    +-- once --+   if the Critic returns fixes

This module holds each agent's work as plain functions (``research``, ``write``, ``critique``) and
the log around it (``_logged``). The order they run in, the one return to the Writer, the typed
state and the checkpoints are the graph in ``app.agents.graph`` (LangGraph, Feature Design 6.5).

Each agent's output is validated against its schema by the gateway and kept in the run log
(``agent_runs.output``), so one agent can be re-run alone from the others' stored outputs. If an
agent fails, the report still completes: its section says "not available" and the run log shows
the failure. The guardrails in ``guardrails`` run on the final draft whatever the Critic said.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentsConfig
from app.agents.guardrails import check_draft
from app.db.enums import AgentName, AgentRunName, AgentRunStatus
from app.db.models import AnalysisRun
from app.llm.gateway import Gateway, get_gateway
from app.llm.tasks import clean_text
from app.prompts.schemas.reports import CriticVerdict
from app.rag.answer import PROMPT_ID, ask
from app.rag.store import RagStore, get_rag_store
from app.services.report_writer import record_agent_run

logger = logging.getLogger(__name__)

NOT_AVAILABLE = "not available"


@dataclass(frozen=True)
class Question:
    key: str  # the finding ID or option it is for
    question: str
    source_set: str = "guidelines"


async def _logged(
    session: AsyncSession,
    run: AnalysisRun,
    agent: AgentName | AgentRunName,
    work: Callable[[], Awaitable[tuple[dict[str, Any], dict[str, Any]]]],
    failed: dict[str, str],
    *,
    label: str | None = None,
    lock: asyncio.Lock | None = None,
) -> dict[str, Any] | None:
    """Run one agent and add its attempt to the run log. ``work`` returns (output, call info).

    A failure is recorded in ``failed`` (under ``label``, default the agent's name, to tell apart
    several tasks of one sub-agent) and in the run log, and the result is None: the report
    completes without that agent's part. ``lock`` is taken around the session use only, never
    around ``work``, so agents running side by side wait only for each other's database writes."""
    started = datetime.now(UTC)
    guard = lock or contextlib.nullcontext()
    try:
        output, info = await work()
    except Exception as exc:
        logger.warning("agent %s failed run=%s: %s", agent.value, run.id, type(exc).__name__)
        failed[label or agent.value] = type(exc).__name__
        async with guard:
            await record_agent_run(
                session,
                run,
                agent,
                status=AgentRunStatus.FAILED,
                error=f"{agent.value} did not complete ({type(exc).__name__})",
                started_at=started,
                finished_at=datetime.now(UTC),
            )
        return None
    async with guard:
        await record_agent_run(
            session,
            run,
            agent,
            status=AgentRunStatus.SUCCEEDED,
            provider=info.get("provider"),
            model=info.get("model"),
            prompt_id=info.get("prompt_id"),
            output=output,
            input_tokens=info.get("input_tokens"),
            output_tokens=info.get("output_tokens"),
            skills=info.get("skills"),
            started_at=started,
            finished_at=datetime.now(UTC),
        )
    return output


# --- Researcher ------------------------------------------------------------------------------


async def research(
    questions: Sequence[Question],
    *,
    case_facts: Sequence[str] = (),
    store: RagStore | None = None,
    gateway: Gateway | None = None,
    concurrency: int = 4,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ask the guideline assistant one question per finding or option (Feature 5).

    Only sentences that passed the assistant's citation checks are kept, so every reference
    resolves to a retrieved passage. ``searches`` records, for each question, how it was searched
    and every passage retrieved, cited or not.
    """
    store = store or get_rag_store()
    limit = asyncio.Semaphore(concurrency)

    async def one(q: Question) -> tuple[Question, Any]:
        async with limit:
            facts = case_facts if q.source_set == "regulation_x" else ()
            return q, await ask(
                q.question, q.source_set, case_facts=facts, store=store, gateway=gateway
            )

    results = await asyncio.gather(*(one(q) for q in questions))
    references: dict[str, dict[str, Any]] = {}
    facts_to_check: list[str] = []
    model: dict[str, Any] = {}
    for q, answer in results:
        model = answer.model or model
        facts_to_check += [f for f in answer.facts_to_check if f not in facts_to_check]
        by_marker = {c["marker"]: c["passage_id"] for c in answer.citations}
        for sentence in answer.sentences:
            for marker in sentence["citations"]:
                pid = by_marker[marker]
                ref = references.setdefault(
                    pid,
                    {"passage_id": pid, "summary": "", "for": [], "label": "", "source": ""},
                )
                if sentence["text"] not in ref["summary"]:
                    ref["summary"] = f"{ref['summary']} {sentence['text']}".strip()
                if q.key not in ref["for"]:
                    ref["for"].append(q.key)
        for p in answer.passages:
            if p["id"] in references:
                references[p["id"]]["label"] = p["label"]
                references[p["id"]]["source"] = f"{p['source_title']}, section {p['heading']}"
    output = {
        "questions": [{"key": q.key, "question": q.question} for q in questions],
        "references": list(references.values()),
        "facts_to_check": facts_to_check,
        "searches": [{"key": q.key, **(answer.search or {})} for q, answer in results],
    }
    return output, {**model, "prompt_id": PROMPT_ID}


def render_guidance(research_output: dict[str, Any] | None) -> str:
    """What the Researcher found, as the Writer and the Critic read it: passages with their IDs,
    facts to check and, when the research was agentic, the gaps the guidelines do not cover and
    the what-if scenarios (each marked as computed by code, not a stored result)."""
    research_output = research_output or {}
    references = research_output.get("references") or []
    gaps = research_output.get("gaps") or []
    scenarios = research_output.get("what_if") or []
    if not references and not gaps and not scenarios:
        return "(no guidance found)"
    rows = [
        clean_text(
            f"- passage {r['passage_id']} | {r.get('source') or 'source not given'} | "
            f"{r.get('label') or 'label unknown'} | for {', '.join(r['for'])}: {r['summary']}"
        )
        for r in references
    ]
    if references and research_output.get("facts_to_check"):
        rows += [clean_text(f"- fact to check: {f}") for f in research_output["facts_to_check"]]
    rows += [
        clean_text(
            f"- not found in the guidelines searched, for {', '.join(g['findings'])}: {g['text']}"
        )
        for g in gaps
    ]
    rows += [
        clean_text(
            f"- what if {s['label']} (for {', '.join(s['findings'])}; a scenario computed by "
            f"code, not a stored result): {s['explanation']}"
        )
        for s in scenarios
    ]
    return "\n".join(rows)


# --- Writer and Critic -----------------------------------------------------------------------


class PillarCheck(Protocol):
    """The checks only one pillar's draft gets, beside the ones every draft gets."""

    def issues(self, draft: dict[str, Any]) -> list[dict[str, str]]: ...

    def fails(self, sentence: str) -> bool:
        """Whether a sentence of a paragraph still fails, so the guardrails remove it."""
        ...


@dataclass
class DraftSpec:
    """What differs between the two reports: the Writer's prompt, model and checks."""

    task: str
    prompt_id: str
    output_model: type[BaseModel]
    variables: Callable[[str], dict[str, Any]]  # fixes text -> prompt variables
    evidence: str  # what the Critic reads the draft against
    allowed: set[Any]  # numbers the text may contain
    known_refs: set[str] | None = None
    known_findings: set[str] | None = None
    pillar: PillarCheck | None = None


async def write(
    spec: DraftSpec, fixes: str, gateway: Gateway | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    call = await (gateway or get_gateway()).run(
        spec.task, spec.prompt_id, spec.variables(fixes), spec.output_model
    )
    return call.output.model_dump(mode="json"), _call_info(call)


def _call_info(call: Any) -> dict[str, Any]:
    """What the run log keeps of a model call: who answered, which prompt, what it used."""
    return {
        "provider": call.provider,
        "model": call.model,
        "prompt_id": call.prompt_id,
        "input_tokens": call.input_tokens,
        "output_tokens": call.output_tokens,
    }


def code_checks(
    spec: DraftSpec, draft: dict[str, Any], config: AgentsConfig
) -> list[dict[str, str]]:
    issues = check_draft(
        draft,
        allowed=spec.allowed,
        extra_words=config.extra_blocked_words,
        known_refs=spec.known_refs,
        known_findings=spec.known_findings,
    )
    if spec.pillar is not None:
        issues += spec.pillar.issues(draft)
    return issues


async def critique(
    spec: DraftSpec, draft: dict[str, Any], issues: list[dict[str, str]], gateway: Gateway | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    checks = "\n".join(f"- {i['where']}: {i['problem']}" for i in issues) or "(none)"
    call = await (gateway or get_gateway()).run(
        "critic",
        "critic@1",
        {"evidence": spec.evidence, "code_checks": checks, "draft": json.dumps(draft, indent=1)},
        CriticVerdict,
    )
    verdict = call.output.model_dump(mode="json")
    if issues and verdict["verdict"] == "pass":
        verdict["verdict"] = "fix"  # code checks are never overruled
    verdict["code_checks"] = issues
    return verdict, _call_info(call)


def fixes_text(verdict: dict[str, Any] | None, issues: list[dict[str, str]]) -> str:
    rows = [f"- {i['where']}: {i['problem']}" for i in issues]
    for fix in (verdict or {}).get("fixes", []):
        rows.append(f"- {fix['where']}: {fix['problem']} Fix: {fix['fix']}")
    return "\n".join(dict.fromkeys(rows)) or "(none)"
