"""The model-calling work of the Supervisor, the Researcher's sub-agents and the tool-using Critic
(Feature Design 6.5). The graph (``app.agents.graph``) decides when each runs; this module is what
each one does.

Every function returns ``(output, call info)`` like the classic agents, so ``_logged`` records it in
the run log the same way. A tool-using agent works in two calls (see ``Gateway.step``): a loop in
which it asks for tools and code runs them, then one schema-checked answer that reads what the tools
returned. Code checks the answer before anything reaches the report (``app.agents.research``).

None of these decide or calculate anything. The what-if analyst's figures come from the what-if
tool, with their working, and the Critic's verdict can never overrule the code checks.
"""

from __future__ import annotations

import json
from typing import Any

from app.agents.context import finding_slice, fit, render_tool_results
from app.agents.findings import render_findings
from app.agents.research import (
    validate_guideline_note,
    validate_plan,
    validate_whatif_note,
)
from app.agents.state import AgentContext
from app.agents.tool_loop import ToolLoopResult, run_tool_loop, tool_call_recorder
from app.agents.tools import ToolContext, tools_for
from app.agents.workflow import DraftSpec, _call_info
from app.db.enums import AgentRunName
from app.llm.gateway import Gateway, get_gateway
from app.llm.tasks import clean_text
from app.prompts.schemas.reports import CriticVerdict
from app.prompts.schemas.research import GuidelineResearchNote, SupervisorDecision, WhatIfNote

TOOL_PHASE = (
    "Use the tools to gather what you need. When you have enough, reply in one short sentence "
    "that you are ready. Do not write the final answer yet."
)
ANSWER_PHASE = (
    "Answer now, in the required format, using only what the tools returned above. "
    "Do not ask for more tools."
)
NO_RESULTS_YET = "(none yet: use the tools)"


def _gateway(ctx: AgentContext) -> Gateway:
    return ctx.gateway or get_gateway()


def _tool_context(ctx: AgentContext, **changes: Any) -> ToolContext:
    """A tool context of this agent's own: what one agent retrieved is not another's to cite."""
    assert ctx.agentic is not None
    values: dict[str, Any] = {
        "session": ctx.session,
        "case_id": ctx.run.case_id,
        "config": ctx.config,
        "store": ctx.agentic.store,
        "dossier": ctx.agentic.dossier,
        "allowed_numbers": ctx.agentic.dossier.allowed_numbers(),
        "lock": ctx.lock,
    }
    values.update(changes)
    return ToolContext(**values)


def _info(loop: ToolLoopResult, answer: Any, prompt_id: str) -> dict[str, Any]:
    """Who answered, and what both calls (the tool loop and the answer) used between them."""
    return {
        "provider": answer.provider,
        "model": answer.model,
        "prompt_id": prompt_id,
        "input_tokens": loop.input_tokens + answer.input_tokens,
        "output_tokens": loop.output_tokens + answer.output_tokens,
    }


def _slices(ctx: AgentContext, task: dict[str, Any]) -> str:
    assert ctx.agentic is not None
    wanted = set(task["findings"])
    text = "\n\n".join(
        finding_slice(ctx.agentic.dossier, f) for f in ctx.agentic.findings if f.id in wanted
    )
    return fit(text, ctx.config.context.max_block_chars)


# --- the Supervisor ----------------------------------------------------------------------------


async def plan_work(
    ctx: AgentContext, round_no: int, notes: str, only: set[str] | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The Supervisor's plan (round one) or follow-up (later rounds), cut down to what is usable.
    ``only`` limits a follow-up to the findings that still have a gap."""
    assert ctx.agentic is not None
    call = await _gateway(ctx).run(
        "supervisor",
        "supervisor@1",
        {
            "findings": fit(
                render_findings(ctx.agentic.findings), ctx.config.context.max_block_chars
            ),
            "notes": notes,
            "round": round_no,
        },
        SupervisorDecision,
    )
    tasks, dropped = validate_plan(
        call.output,
        known={f.id for f in ctx.agentic.findings},
        limit=ctx.config.graph.max_research_tasks,
        only=only,
    )
    return {"round": round_no, "tasks": tasks, "dropped": dropped}, _call_info(call)


# --- the sub-agents ----------------------------------------------------------------------------


async def guideline_work(
    ctx: AgentContext, task: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Search the guidelines with tools, then report what the passages read say."""
    assert ctx.agentic is not None
    tools = tools_for("search_passages", "get_passage")
    tool_ctx = _tool_context(ctx)
    scope = ",".join(task["findings"])
    variables = {
        "task": clean_text(task["ask"]),
        "finding": _slices(ctx, task),
        "tool_results": NO_RESULTS_YET,
        "phase": TOOL_PHASE,
    }
    loop = await run_tool_loop(
        gateway=_gateway(ctx),
        task="guideline_researcher",
        prompt_id="guideline-researcher@1",
        variables=variables,
        tools=tools,
        ctx=tool_ctx,
        max_steps=ctx.config.tools.steps_for(AgentRunName.GUIDELINE_RESEARCHER.value),
        record=tool_call_recorder(
            ctx.session, ctx.run, AgentRunName.GUIDELINE_RESEARCHER, scope, ctx.lock
        ),
    )
    answer = await _gateway(ctx).run(
        "guideline_researcher",
        "guideline-researcher@1",
        {
            **variables,
            "tool_results": render_tool_results(
                loop.executed, ctx.config.context.max_transcript_chars
            ),
            "phase": ANSWER_PHASE,
        },
        GuidelineResearchNote,
    )
    checked, removed = validate_guideline_note(
        answer.output, retrieved=tool_ctx.retrieved, store=ctx.agentic.store
    )
    output = {
        "scope": task["findings"],
        "ask": task["ask"],
        **checked,
        "removed": removed,
        "steps": loop.steps,
        "exhausted": loop.exhausted,
        "tool_calls": len(loop.executed),
    }
    return output, _info(loop, answer, "guideline-researcher@1")


async def whatif_work(
    ctx: AgentContext, task: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Try what-if changes with the tool, then describe the scenarios in the tool's own figures."""
    assert ctx.agentic is not None
    tools = tools_for("what_if")
    tool_ctx = _tool_context(ctx)
    scope = ",".join(task["findings"])
    variables = {
        "task": clean_text(task["ask"]),
        "finding": _slices(ctx, task),
        "tool_results": NO_RESULTS_YET,
        "phase": TOOL_PHASE,
    }
    loop = await run_tool_loop(
        gateway=_gateway(ctx),
        task="whatif_analyst",
        prompt_id="whatif-analyst@1",
        variables=variables,
        tools=tools,
        ctx=tool_ctx,
        max_steps=ctx.config.tools.steps_for(AgentRunName.WHATIF_ANALYST.value),
        record=tool_call_recorder(
            ctx.session, ctx.run, AgentRunName.WHATIF_ANALYST, scope, ctx.lock
        ),
    )
    answer = await _gateway(ctx).run(
        "whatif_analyst",
        "whatif-analyst@1",
        {
            **variables,
            "tool_results": render_tool_results(
                loop.executed, ctx.config.context.max_transcript_chars
            ),
            "phase": ANSWER_PHASE,
        },
        WhatIfNote,
    )
    scenarios, removed = validate_whatif_note(
        answer.output,
        executed=loop.executed,
        allowed=tool_ctx.computed_numbers | tool_ctx.allowed_numbers,
    )
    output = {
        "scope": task["findings"],
        "ask": task["ask"],
        "scenarios": scenarios,
        "removed": removed,
        "steps": loop.steps,
        "exhausted": loop.exhausted,
        "tool_calls": len(loop.executed),
    }
    return output, _info(loop, answer, "whatif-analyst@1")


# --- the Critic, with tools --------------------------------------------------------------------


async def critic_work(
    ctx: AgentContext, spec: DraftSpec, draft: dict[str, Any], issues: list[dict[str, str]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The Critic's reading check with tools to look up evidence and run the wording checks.

    The code checks still run first and are never overruled: a "pass" with code issues is a
    "fix". Everything the Critic reads that came from the case goes through ``clean_text``."""
    tool_ctx = _tool_context(ctx, allowed_numbers=spec.allowed)
    checks = "\n".join(clean_text(f"- {i['where']}: {i['problem']}") for i in issues) or "(none)"
    variables = {
        "evidence": fit(spec.evidence, ctx.config.context.max_block_chars),
        "code_checks": checks,
        "draft": clean_text(json.dumps(draft)),
        "tool_results": NO_RESULTS_YET,
        "phase": TOOL_PHASE,
    }
    loop = await run_tool_loop(
        gateway=_gateway(ctx),
        task="critic",
        prompt_id="critic@2",
        variables=variables,
        tools=tools_for("lookup_evidence", "check_wording"),
        ctx=tool_ctx,
        max_steps=ctx.config.tools.steps_for(AgentRunName.CRITIC.value),
        record=tool_call_recorder(ctx.session, ctx.run, AgentRunName.CRITIC, None, ctx.lock),
    )
    answer = await _gateway(ctx).run(
        "critic",
        "critic@2",
        {
            **variables,
            "tool_results": render_tool_results(
                loop.executed, ctx.config.context.max_transcript_chars
            ),
            "phase": ANSWER_PHASE,
        },
        CriticVerdict,
    )
    verdict = answer.output.model_dump(mode="json")
    if issues and verdict["verdict"] == "pass":
        verdict["verdict"] = "fix"  # code checks are never overruled
    verdict["code_checks"] = issues
    verdict["tool_calls"] = len(loop.executed)
    return verdict, _info(loop, answer, "critic@2")
