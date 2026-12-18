"""The Supervisor and the research step of the personal loan graph (docs: "Subagents": the
supervisor's tools are the sub-agents).

    create_agent(supervisor) -- tools --> ask_policy_researcher, ask_whatif_analyst, coverage

The Supervisor decides which findings get a closer look and who looks. Code then decides what is
left: a research step for every check no one has recorded (``with_checks_task``), the fixed tasks
if nothing usable came back, and the merge of the checked results into the Researcher's report.
The Supervisor never writes into the report.
"""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Any

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool
from langgraph.runtime import Runtime
from pydantic import BaseModel, Field

from app.agents.common.context import fit
from app.agents.common.findings import render_findings
from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.logged import logged
from app.agents.common.nodes import report
from app.agents.common.research import GUIDELINE, find_gaps, merge_research
from app.agents.common.state import ReportContext, ReportState
from app.agents.personal_banking.case import PlCase, with_checks_task
from app.agents.personal_banking.policy_researcher import ask_policy_researcher_tool, policy_work
from app.agents.personal_banking.tasks import Task, TaskBook, execute_task
from app.agents.personal_banking.whatif_analyst import ask_whatif_analyst_tool
from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolOutput
from app.db.enums import AgentName, AgentRunName

PROMPT_ID = "pl-supervisor@3"
SUPERVISOR = AgentRunName.SUPERVISOR.value


class ResearchFailed(Exception):
    """Every sub-agent task failed, so there is no research to report."""


class CoverageArgs(BaseModel):
    findings: list[str] | None = Field(
        default=None,
        max_length=8,
        description="Only these finding IDs; leave out to list every finding asked about.",
    )


def coverage_tool(book: TaskBook) -> BaseTool:
    """The code-only tool: which findings asked about still have no supporting passage."""

    @tool("coverage", args_schema=CoverageArgs, response_format="content_and_artifact")
    async def coverage(
        runtime: ToolRuntime[ToolContext], findings: list[str] | None = None
    ) -> tuple[str, ToolOutput]:
        """
        List the findings you asked the policy researcher about that still have no supporting
        passage.

        Code answers it from the results so far; it changes nothing. Call it once before you
        finish. A finding listed here may be asked about once more in different words.
        """
        gaps = [
            f for f in find_gaps(runtime.context.task_results) if findings is None or f in findings
        ]
        text = (
            "no supporting passage yet for: " + ", ".join(gaps)
            if gaps
            else "every finding asked about has a supporting passage"
        )
        return f"{text}. Tasks asked so far: {len(book.tasks)}.", ToolOutput(
            data={"gaps": gaps}, summary=f"{len(gaps)} findings without a passage"
        )

    return coverage


def default_tasks(case: PlCase) -> list[Task]:
    """What runs if the Supervisor got nothing usable: the policy behind each failed check."""
    return [
        {
            "findings": [f.id],
            "agent": GUIDELINE,
            "ask": f"What does the policy say about this: {f.draft.title}?",
        }
        for f in case.findings
        if f.code.startswith("R-")
    ]


async def _run_many(
    base: ToolContext, case: PlCase, tasks: list[Task], concurrency: int
) -> list[dict[str, Any]]:
    """Tasks the code runs itself (no Supervisor), at most ``concurrency`` side by side."""
    limit = asyncio.Semaphore(concurrency)

    async def one(task: Task) -> dict[str, Any]:
        async with limit:
            return await execute_task(
                base, AgentRunName.GUIDELINE_RESEARCHER, task, partial(policy_work, case=case)
            )

    return list(await asyncio.gather(*(one(t) for t in tasks)))


def make_research_node(case: PlCase) -> Any:
    """The graph's research step, for one case (its findings and its what-if tool)."""

    async def research_node(state: ReportState, runtime: Runtime[ReportContext]) -> dict[str, Any]:
        ctx = runtime.context
        await report(ctx, "research")
        failed = dict(state["failed"])
        config = ctx.config
        base = ctx.tool_context(
            AgentRunName.SUPERVISOR, allowed_numbers=set(case.dossier.allowed_numbers())
        )
        book = TaskBook(known={f.id for f in case.findings}, limit=config.graph.max_research_tasks)

        async def supervise() -> tuple[dict[str, Any], dict[str, Any]]:
            agent, user = make_agent(
                SUPERVISOR,
                PROMPT_ID,
                {"findings": fit(render_findings(case.findings), config.context.max_block_chars)},
                [
                    ask_policy_researcher_tool(case, book),
                    ask_whatif_analyst_tool(case, book),
                    coverage_tool(book),
                ],
                max_steps=config.tools.steps_for(SUPERVISOR),
                max_calls_per_turn=config.graph.research_concurrency,
            )
            result = await run_agent(agent, user, base)
            plan = {"round": 1, "tasks": list(book.tasks), "dropped": list(book.dropped)}
            return plan, result.info

        await logged(
            ctx.session, ctx.run, AgentRunName.SUPERVISOR, supervise, failed, lock=ctx.lock
        )
        results = list(base.task_results)

        source = "supervisor"
        if not any(r["ok"] for r in results):  # nothing usable came back: the fixed tasks
            fixed = default_tasks(case)[: config.graph.max_research_tasks]
            results += await _run_many(base, case, fixed, config.graph.research_concurrency)
            source = "default"

        # Round one: code makes sure every check not recorded yet has a policy lookup.
        planned = [r["task"] for r in results]
        with_added, added_for = with_checks_task(planned, case.findings)
        if added_for:
            results += await _run_many(base, case, with_added[len(planned) :], 1)

        for result in results:
            if not result["ok"] and result["error"]:
                failed[result["label"]] = result["error"]

        async def merge() -> tuple[dict[str, Any], dict[str, Any]]:
            if results and not any(r["ok"] for r in results):
                raise ResearchFailed("every sub-agent task failed")
            merged = merge_research(results, ctx.store)
            if case.no_loan_fits:  # code's own finding, whatever the Supervisor asked for
                merged["what_if"].append(case.no_loan_fits)
            merged["plan"] = {
                "source": source,
                "rounds": 1,
                "tasks": [r["task"] for r in results],
                **({"added_for": added_for} if added_for else {}),
            }
            return merged, {}  # code only: no model call of its own

        research = await logged(
            ctx.session, ctx.run, AgentName.RESEARCHER, merge, failed, lock=ctx.lock
        )
        return {"research": research, "failed": failed}

    return research_node
