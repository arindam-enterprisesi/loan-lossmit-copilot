"""The loss mitigation case as a LangGraph graph over its stages (research R1 and R6).

    intake -> documents -> hardship_reading -> budget -> confirmation -> rules -> report_graph

* Every route is code: this graph calls no model of its own. The hardship reading and the labelling
  of statement lines call one through ``app.llm.gateway``, the report graph's agents through
  ``app.llm.models``.
* A stage that is ``blocked`` or ``failed`` ends the pass; the next start begins at the top and each
  runner skips a stage whose inputs have not changed, so no finished stage is repeated.
* ``confirmation`` is the only pause. While any of the four judgements is unconfirmed it calls
  ``interrupt``; the job ends and the pass stays open. On resume the database is read again (the
  resume value is only a signal), and if an earlier stage is no longer current the pass goes back to
  the first such stage.
* ``report_graph`` runs the report graph (``loss_mitigation.graph``) on the waterfall's own run,
  carrying an unfinished one on from its checkpoint when it was started from the same research
  inputs.

The state holds only IDs, stage outcomes and reasons. The thread is the ``lm_pipeline`` run.

LangGraph may still be storing a step's writes while the next node runs, so each node and the saver
take the same lock: their database sessions never work at the same time.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypedDict

from langgraph.checkpoint.base import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from app.agents.checkpoint import PgCheckpointSaver
from app.agents.common.runner import unfinished_state
from app.agents.common.state import ProgressFn
from app.agents.config import AgentsConfig, get_agents_config
from app.agents.loss_mitigation.graph import build_graph
from app.agents.loss_mitigation.run import run_lm_agents
from app.db.enums import CaseStageOutcome, PipelineStage
from app.llm.models import is_overridden
from app.rag.store import RagStore
from app.services import case_pipeline, case_stages, reports
from app.services.pipeline import cause_chain
from app.settings import get_settings

logger = logging.getLogger(__name__)

NO_MODEL = "no model configured"
REPORT_FAILED = "The report could not be written."
# How far through the pass each stage's start leaves the job; the report graph fills the rest.
PROGRESS: dict[PipelineStage, float] = {
    PipelineStage.INTAKE: 0.05,
    PipelineStage.DOCUMENTS: 0.1,
    PipelineStage.HARDSHIP_READING: 0.2,
    PipelineStage.BUDGET: 0.35,
    PipelineStage.CONFIRMATION: 0.5,
    PipelineStage.RULES: 0.55,
    PipelineStage.REPORT: 0.6,
}
REPORT_SHARE = 0.38
# The stages the confirmation rests on, in order: a resumed pass goes back to the first that is
# not current.
BEFORE_THE_PAUSE = (
    PipelineStage.INTAKE,
    PipelineStage.DOCUMENTS,
    PipelineStage.HARDSHIP_READING,
    PipelineStage.BUDGET,
)
REPORT_NODE = "report_graph"


class CaseState(TypedDict):
    outcomes: dict[str, str]  # stage -> outcome, of the stages this pass has reached
    reasons: dict[str, str]  # stage -> why it stopped the pass
    ended: str | None  # the stage that ended the pass (blocked or failed)
    back_to: str | None  # a resumed pass: the earlier stage to run again


def initial_state() -> CaseState:
    return {"outcomes": {}, "reasons": {}, "ended": None, "back_to": None}


@dataclass
class CaseContext:
    """What the stages need that is not plain data. Never stored in a checkpoint."""

    case_id: uuid.UUID
    pass_id: uuid.UUID
    deps: case_pipeline.PipelineDeps
    store: RagStore | None = None
    config: AgentsConfig | None = None
    progress: ProgressFn | None = None
    resumed: bool = False  # this job resumes a paused pass and has not yet re-checked it
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # shared with the saver


async def _tell(ctx: CaseContext, stage: str, value: float) -> None:
    if ctx.progress is None:
        return
    try:
        await ctx.progress(stage, value)
    except Exception as exc:  # a progress report never fails a pass
        logger.warning("progress report failed pass=%s: %s", ctx.pass_id, type(exc).__name__)


def _noted(
    state: CaseState, stage: PipelineStage, outcome: CaseStageOutcome, reason: str | None
) -> dict[str, Any]:
    ends = outcome in (CaseStageOutcome.BLOCKED, CaseStageOutcome.FAILED)
    reasons = dict(state["reasons"])
    if reason is not None:
        reasons[stage.value] = reason
    else:
        reasons.pop(stage.value, None)
    return {
        "outcomes": {**state["outcomes"], stage.value: outcome.value},
        "reasons": reasons,
        "ended": stage.value if ends else None,
        "back_to": None,
    }


def stage_node(stage: PipelineStage) -> Any:
    async def node(state: CaseState, runtime: Runtime[CaseContext]) -> dict[str, Any]:
        ctx = runtime.context
        async with ctx.lock:
            await _tell(ctx, stage.value, PROGRESS[stage])
            result = await case_pipeline.run_stage(ctx.deps, ctx.case_id, stage, ctx.pass_id)
        return _noted(state, stage, result.outcome, result.reason)

    return node


async def _first_not_current(ctx: CaseContext) -> PipelineStage | None:
    async with ctx.deps.factory() as session:
        states = await case_stages.load_states(session, ctx.case_id, settings=ctx.deps.settings)
    found = {s.stage: s.status for s in states}
    return next((s for s in BEFORE_THE_PAUSE if found[s] != "done"), None)


async def confirmation_node(state: CaseState, runtime: Runtime[CaseContext]) -> dict[str, Any]:
    """Pauses while a person has not confirmed all four judgements. This node runs again from its
    start on resume, so everything it decides is read from the database each time."""
    ctx = runtime.context
    stage = PipelineStage.CONFIRMATION
    while True:
        async with ctx.lock:
            if ctx.resumed:
                ctx.resumed = False  # checked once for this resume
                if (earlier := await _first_not_current(ctx)) is not None:
                    return {"back_to": earlier.value}
            await _tell(ctx, stage.value, PROGRESS[stage])
            result = await case_pipeline.run_stage(ctx.deps, ctx.case_id, stage, ctx.pass_id)
        if result.outcome is not CaseStageOutcome.WAITING:
            return _noted(state, stage, result.outcome, result.reason)
        # The first time, this stops the graph. A resumed pass gets past the interrupts it has
        # answered and stops at the next one if something is still unconfirmed.
        interrupt({"waiting_for": "confirmation"})


async def _report_stage(ctx: CaseContext) -> tuple[CaseStageOutcome, str | None]:
    """Research and report, unless both are current."""
    async with ctx.deps.factory() as session:
        states = await case_stages.load_states(session, ctx.case_id, settings=ctx.deps.settings)
        found = {s.stage: s.status for s in states}
        if found[PipelineStage.RESEARCH] == found[PipelineStage.REPORT] == "done":
            return CaseStageOutcome.DONE, None
    if get_settings().pipeline_llm == "fake" and not is_overridden():
        return CaseStageOutcome.FAILED, NO_MODEL
    try:
        async with ctx.deps.factory() as session:
            run = await reports.latest_waterfall_run(session, ctx.case_id)
            if run is None:
                raise LookupError("no waterfall run to report on")
            unfinished = await unfinished_state(build_graph, session, run.id)
            current = await case_stages.fingerprint(
                session, ctx.case_id, PipelineStage.RESEARCH, ctx.deps.settings
            )
            fingerprints = (unfinished.get("fingerprints") or {}) if unfinished else {}
            started_from = fingerprints.get("research")

            async def progress(stage: str, value: float) -> None:
                start = PROGRESS[PipelineStage.REPORT]
                await _tell(ctx, PipelineStage.REPORT.value, start + REPORT_SHARE * value)

            await run_lm_agents(
                session,
                run,
                resume=started_from == current,
                config=ctx.config or get_agents_config(),
                store=ctx.store,
                progress=progress,
                pipeline_run_id=ctx.pass_id,
            )
            await session.commit()
    except Exception as exc:
        logger.warning("report stage failed pass=%s: %s", ctx.pass_id, cause_chain(exc))
        return CaseStageOutcome.FAILED, REPORT_FAILED
    return CaseStageOutcome.DONE, None


async def report_node(state: CaseState, runtime: Runtime[CaseContext]) -> dict[str, Any]:
    ctx = runtime.context
    stage = PipelineStage.REPORT
    async with ctx.lock:
        await _tell(ctx, stage.value, PROGRESS[stage])
        outcome, reason = await _report_stage(ctx)
        if outcome is CaseStageOutcome.FAILED:
            # A finished report records itself (in ``run``); a failure is recorded here.
            async with ctx.deps.factory() as session:
                await case_stages.append_record(
                    session,
                    ctx.case_id,
                    stage,
                    outcome,
                    await case_stages.fingerprint(session, ctx.case_id, stage, ctx.deps.settings),
                    pipeline_run_id=ctx.pass_id,
                    reason=reason,
                )
                await session.commit()
    return _noted(state, stage, outcome, reason)


def _after(following: str) -> Callable[[CaseState], str]:
    def route(state: CaseState) -> str:
        return END if state["ended"] else following

    return route


def after_confirmation(state: CaseState) -> str:
    if state["back_to"]:
        return state["back_to"]
    return END if state["ended"] else PipelineStage.RULES.value


def build_case_graph(saver: PgCheckpointSaver) -> Any:
    graph = StateGraph(CaseState, context_schema=CaseContext)
    ordered = (*BEFORE_THE_PAUSE, PipelineStage.CONFIRMATION)
    for stage in (*BEFORE_THE_PAUSE, PipelineStage.RULES):
        graph.add_node(stage.value, stage_node(stage))
    graph.add_node(PipelineStage.CONFIRMATION.value, confirmation_node)
    graph.add_node(REPORT_NODE, report_node)

    graph.add_edge(START, PipelineStage.INTAKE.value)
    for stage, following in itertools.pairwise(ordered):
        graph.add_conditional_edges(stage.value, _after(following.value), [following.value, END])
    graph.add_conditional_edges(
        PipelineStage.CONFIRMATION.value,
        after_confirmation,
        [*(s.value for s in BEFORE_THE_PAUSE), PipelineStage.RULES.value, END],
    )
    graph.add_conditional_edges(PipelineStage.RULES.value, _after(REPORT_NODE), [REPORT_NODE, END])
    graph.add_edge(REPORT_NODE, END)
    return graph.compile(checkpointer=saver)


@dataclass(frozen=True)
class PassOutcome:
    paused: bool
    ended: str | None = None  # the stage that ended the pass, when it did not reach its end
    reason: str | None = None


async def run_case_graph(ctx: CaseContext) -> PassOutcome:
    """Run the pass on its thread until it pauses or ends. A thread stopped at the pause is
    resumed; one stopped anywhere else carries on from its last checkpoint (a worker that
    stopped, a job delivered again); a new thread starts at the top."""
    config: RunnableConfig = {
        "configurable": {"thread_id": str(ctx.pass_id)},
        # For LangSmith (ignored while tracing is off): names and the case ID, never case text.
        # Not ``metadata``: see the same note in app/agents/common/runner.py.
        "run_name": "agents.lm_case_pipeline",
        "tags": ["mortgage", f"case:{ctx.case_id}"],
    }
    async with ctx.deps.factory() as session:
        graph = build_case_graph(PgCheckpointSaver(session, ctx.lock, commit=True))
        snapshot = await graph.aget_state(config)
        graph_input: Any
        if snapshot.interrupts:
            ctx.resumed = True
            graph_input = Command(resume=True)
        elif snapshot.next:
            graph_input = None
        else:
            graph_input = initial_state()
        final = await graph.ainvoke(graph_input, config, context=ctx, durability="sync")
        await session.commit()
    if "__interrupt__" in final:
        return PassOutcome(paused=True)
    ended = final.get("ended")
    return PassOutcome(paused=False, ended=ended, reason=final["reasons"].get(ended or ""))
