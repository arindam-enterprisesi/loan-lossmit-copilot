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
from collections.abc import Sequence
from typing import Any, TypeVar

from pydantic import BaseModel

from app.agents.context import finding_slice, fit, render_tool_results
from app.agents.findings import render_findings
from app.agents.lm_research import LmCase, render_items, validate_lm_plan
from app.agents.pl_case import PlCase, with_checks_task
from app.agents.research import (
    validate_guideline_note,
    validate_plan,
    validate_whatif_note,
    with_open_checks,
    without_unknown_figures,
)
from app.agents.skills import Skill, render_skills, select, select_all
from app.agents.state import AgentContext
from app.agents.tool_loop import ToolLoopResult, run_tool_loop, tool_call_recorder
from app.agents.tools import Tool, ToolContext, tools_for
from app.agents.workflow import DraftSpec, _call_info
from app.db.enums import AgentRunName
from app.llm.checks import numbers_in
from app.llm.gateway import Gateway, get_gateway
from app.llm.tasks import clean_text
from app.prompts.schemas.reports import CriticVerdict
from app.prompts.schemas.research import (
    GuidelineResearchNote,
    LmSupervisorDecision,
    SupervisorDecision,
    WhatIfNote,
)

TOOL_PHASE = (
    "Use the tools to gather what you need. When you have enough, reply in one short sentence "
    "that you are ready. Do not write the final answer yet."
)
ANSWER_PHASE = (
    "Answer now, in the required format, using only what the tools returned above. "
    "Do not ask for more tools."
)
NO_RESULTS_YET = "(none yet: use the tools)"
RUN_THE_RULES = (
    "You have not called rules_what_if, so there is no scenario to describe yet. Call it now with "
    "one change."
)

Answer = TypeVar("Answer", bound=BaseModel)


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
        "allowed_numbers": set(
            ctx.agentic.dossier.allowed_numbers()
            if ctx.agentic.allowed_numbers is None
            else ctx.agentic.allowed_numbers
        ),
        "lock": ctx.lock,
        "scenario_numbers": ctx.scenario_numbers,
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


async def _tool_agent(
    ctx: AgentContext,
    agent: AgentRunName,
    prompt_id: str,
    variables: dict[str, Any],
    tools: dict[str, Tool],
    tool_ctx: ToolContext,
    output_model: type[Answer],
    *,
    scope: str | None = None,
    skills: Sequence[Skill] = (),
    require_tool: str | None = None,
    reminder: str = "",
) -> tuple[Answer, ToolLoopResult, dict[str, Any]]:
    """A tool-using agent's two calls: the loop in which code runs the tools it asks for, then one
    schema-checked answer that reads what they returned. The call info names the skills given."""
    task = agent.value  # the model task and the run log use the agent's name
    variables = {**variables, "tool_results": NO_RESULTS_YET, "phase": TOOL_PHASE}
    loop = await run_tool_loop(
        gateway=_gateway(ctx),
        task=task,
        prompt_id=prompt_id,
        variables=variables,
        tools=tools,
        ctx=tool_ctx,
        max_steps=ctx.config.tools.steps_for(agent.value),
        record=tool_call_recorder(ctx.session, ctx.run, agent, scope, ctx.lock),
        require_tool=require_tool,
        reminder={"phase": f"{reminder} {TOOL_PHASE}"} if require_tool else None,
    )
    answer = await _gateway(ctx).run(
        task,
        prompt_id,
        {
            **variables,
            "tool_results": render_tool_results(
                loop.executed, ctx.config.context.max_transcript_chars
            ),
            "phase": ANSWER_PHASE,
        },
        output_model,
    )
    info = _info(loop, answer, prompt_id)
    if skills:
        info["skills"] = [s.id for s in skills]
    return answer.output, loop, info


def _counts(loop: ToolLoopResult) -> dict[str, Any]:
    return {"steps": loop.steps, "exhausted": loop.exhausted, "tool_calls": len(loop.executed)}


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
    tool_ctx = _tool_context(ctx)
    note, loop, info = await _tool_agent(
        ctx,
        AgentRunName.GUIDELINE_RESEARCHER,
        "guideline-researcher@1",
        {"task": clean_text(task["ask"]), "finding": _slices(ctx, task)},
        tools_for("search_passages", "get_passage"),
        tool_ctx,
        GuidelineResearchNote,
        scope=",".join(task["findings"]),
    )
    checked, removed = validate_guideline_note(
        note, retrieved=tool_ctx.retrieved, store=ctx.agentic.store
    )
    output = {"scope": task["findings"], "ask": task["ask"], **checked, "removed": removed}
    return {**output, **_counts(loop)}, info


async def whatif_work(
    ctx: AgentContext, task: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Try what-if changes with the tool, then describe the scenarios in the tool's own figures."""
    tool_ctx = _tool_context(ctx)
    note, loop, info = await _tool_agent(
        ctx,
        AgentRunName.WHATIF_ANALYST,
        "whatif-analyst@1",
        {"task": clean_text(task["ask"]), "finding": _slices(ctx, task)},
        tools_for("what_if"),
        tool_ctx,
        WhatIfNote,
        scope=",".join(task["findings"]),
    )
    scenarios, removed = validate_whatif_note(
        note, executed=loop.executed, allowed=tool_ctx.computed_numbers | tool_ctx.allowed_numbers
    )
    output = {
        "scope": task["findings"],
        "ask": task["ask"],
        "scenarios": scenarios,
        "removed": removed,
    }
    return {**output, **_counts(loop)}, info


# --- the Critic, with tools --------------------------------------------------------------------


async def _critic(
    ctx: AgentContext,
    spec: DraftSpec,
    draft: dict[str, Any],
    issues: list[dict[str, str]],
    prompt_id: str,
    tools: dict[str, Tool],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The Critic's reading check with tools. The code checks ran first and are never overruled:
    a "pass" with code issues is a "fix". Everything it reads that came from the case goes through
    ``clean_text``."""
    checks = "\n".join(clean_text(f"- {i['where']}: {i['problem']}") for i in issues) or "(none)"
    answer, loop, info = await _tool_agent(
        ctx,
        AgentRunName.CRITIC,
        prompt_id,
        {
            "evidence": fit(spec.evidence, ctx.config.context.max_block_chars),
            "code_checks": checks,
            "draft": clean_text(json.dumps(draft)),
        },
        tools,
        _tool_context(ctx, allowed_numbers=spec.allowed),
        CriticVerdict,
    )
    verdict = answer.model_dump(mode="json")
    if issues and verdict["verdict"] == "pass":
        verdict["verdict"] = "fix"  # code checks are never overruled
    verdict["code_checks"] = issues
    verdict["tool_calls"] = len(loop.executed)
    return verdict, info


async def critic_work(
    ctx: AgentContext, spec: DraftSpec, draft: dict[str, Any], issues: list[dict[str, str]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Underwriting's Critic: it can look up evidence and run the wording checks."""
    tools = tools_for("lookup_evidence", "check_wording")
    return await _critic(ctx, spec, draft, issues, "critic@2", tools)


# --- loss mitigation ---------------------------------------------------------------------------


async def lm_plan_work(
    ctx: AgentContext, case: LmCase, round_no: int, notes: str, only: set[str] | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The loss mitigation Supervisor's plan over the items code listed. It has no tools."""
    assert ctx.agentic is not None
    call = await _gateway(ctx).run(
        "supervisor",
        "lm-supervisor@1",
        {"items": render_items(case.items, only), "notes": notes, "round": round_no},
        LmSupervisorDecision,
    )
    tasks, dropped = validate_lm_plan(
        call.output,
        case.items,
        limit=ctx.agentic.task_limit or ctx.config.graph.max_research_tasks,
        only=only,
    )
    return {"round": round_no, "tasks": tasks, "dropped": dropped}, _call_info(call)


async def _lm_search(
    ctx: AgentContext,
    case: LmCase,
    task: dict[str, Any],
    agent: AgentRunName,
    prompt_id: str,
    source_set: str,
    extra_tool: str,
    skills: list[Skill],
) -> tuple[dict[str, Any], dict[str, Any]]:
    assert ctx.agentic is not None
    tool_ctx = _tool_context(ctx, sources=frozenset({source_set}))
    note, loop, info = await _tool_agent(
        ctx,
        agent,
        prompt_id,
        {
            "task": clean_text(task["ask"]),
            "items": render_items(case.items, task["findings"]),
            "skills": render_skills(skills),
        },
        tools_for("search_passages", "get_passage", extra_tool),
        tool_ctx,
        GuidelineResearchNote,
        scope=",".join(task["findings"]),
        skills=skills,
    )
    checked, removed = validate_guideline_note(
        note, retrieved=tool_ctx.retrieved, store=ctx.agentic.store
    )
    output = {"scope": task["findings"], "ask": task["ask"], **checked, "removed": removed}
    return {**output, **_counts(loop)}, info


async def lm_guideline_work(
    ctx: AgentContext, case: LmCase, task: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The investor guide researcher: it can search and open the investor guide only."""
    return await _lm_search(
        ctx,
        case,
        task,
        AgentRunName.GUIDELINE_RESEARCHER,
        "lm-guide-researcher@3",
        "guidelines",
        "get_waterfall_option",
        select_all("guideline_researcher", case.reached(task["findings"])),
    )


async def lm_regulation_work(
    ctx: AgentContext, case: LmCase, task: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The Regulation X researcher: it can search and open Regulation X only."""
    return await _lm_search(
        ctx,
        case,
        task,
        AgentRunName.REGULATION_RESEARCHER,
        "regulation-researcher@1",
        "regulation_x",
        "get_case_facts",
        select("regulation_researcher", case.completeness),
    )


async def lm_whatif_work(
    ctx: AgentContext, case: LmCase, task: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The what-if analyst: the investor's own rules run again with something changed."""
    tool_ctx = _tool_context(ctx)
    skills = select("whatif_analyst", str(task["change"]))
    note, loop, info = await _tool_agent(
        ctx,
        AgentRunName.WHATIF_ANALYST,
        "lm-whatif-analyst@4",
        {
            "task": clean_text(task["ask"]),
            "items": render_items(case.items, task["findings"]),
            "skills": render_skills(skills),
        },
        tools_for("rules_what_if", "get_waterfall_option"),
        tool_ctx,
        WhatIfNote,
        scope=",".join(task["findings"]),
        skills=skills,
        require_tool="rules_what_if",
        reminder=RUN_THE_RULES,
    )
    scenarios, removed = validate_whatif_note(
        note, executed=loop.executed, allowed=tool_ctx.computed_numbers | tool_ctx.allowed_numbers
    )
    output = {
        "scope": task["findings"],
        "ask": task["ask"],
        "scenarios": [{**s, "change": task["change"]} for s in scenarios],
        "removed": removed,
    }
    return {**output, **_counts(loop)}, info


async def lm_critic_work(
    ctx: AgentContext, spec: DraftSpec, draft: dict[str, Any], issues: list[dict[str, str]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The loss mitigation Critic: it can also read the hardship categories and test claims."""
    tools = tools_for(
        "lookup_evidence", "check_wording", "get_hardship_profile", "check_option_claims"
    )
    return await _critic(ctx, spec, draft, issues, "lm-critic@1", tools)


# --- personal loans ----------------------------------------------------------------------------


async def pl_plan_work(
    ctx: AgentContext, round_no: int, notes: str, only: set[str] | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The personal loan Supervisor's plan. It has no tools."""
    assert ctx.agentic is not None
    call = await _gateway(ctx).run(
        "supervisor",
        "pl-supervisor@2",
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
    plan: dict[str, Any] = {"round": round_no, "tasks": tasks, "dropped": dropped}
    if only is None:  # round 1; a follow-up is only for findings with a gap
        plan["tasks"], added = with_checks_task(tasks, ctx.agentic.findings)
        if added:
            plan["added_for"] = added
    return plan, _call_info(call)


async def pl_policy_work(
    ctx: AgentContext, case: PlCase, task: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The policy researcher: it searches the credit policy, addendum and rate sheet only."""
    assert ctx.agentic is not None
    tool_ctx = _tool_context(ctx)
    note, loop, info = await _tool_agent(
        ctx,
        AgentRunName.GUIDELINE_RESEARCHER,
        "pl-researcher@2",
        {
            "task": clean_text(task["ask"]),
            "finding": case.slice(task["findings"]),
            "sections": case.sections,
        },
        tools_for("search_passages", "get_passage"),
        tool_ctx,
        GuidelineResearchNote,
        scope=",".join(task["findings"]),
    )
    checked, removed = validate_guideline_note(
        note, retrieved=tool_ctx.retrieved, store=ctx.agentic.store
    )
    read = [p for p in map(ctx.agentic.store.passage, tool_ctx.retrieved) if p is not None]
    known = tool_ctx.allowed_numbers | numbers_in(*(f"{p.heading} {p.text}" for p in read))
    without_unknown_figures(checked, removed, known)
    output = {"scope": task["findings"], "ask": task["ask"], **checked, "removed": removed}
    return {**output, **_counts(loop)}, info


async def pl_whatif_work(
    ctx: AgentContext, case: PlCase, task: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The what-if analyst: the same loan calculator and policy checks, on other terms."""
    tool_ctx = _tool_context(ctx)
    note, loop, info = await _tool_agent(
        ctx,
        AgentRunName.WHATIF_ANALYST,
        "pl-whatif-analyst@1",
        {"task": clean_text(task["ask"]), "finding": case.slice(task["findings"])},
        {case.what_if.name: case.what_if},
        tool_ctx,
        WhatIfNote,
        scope=",".join(task["findings"]),
    )
    scenarios, removed = validate_whatif_note(
        note, executed=loop.executed, allowed=tool_ctx.computed_numbers | tool_ctx.allowed_numbers
    )
    with_open_checks(scenarios, loop.executed)
    output = {
        "scope": task["findings"],
        "ask": task["ask"],
        "scenarios": scenarios,
        "removed": removed,
    }
    return {**output, **_counts(loop)}, info


async def pl_critic_work(
    ctx: AgentContext, spec: DraftSpec, draft: dict[str, Any], issues: list[dict[str, str]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The personal loan Critic: it can look up evidence and run the wording checks."""
    tools = tools_for("lookup_evidence", "check_wording")
    return await _critic(ctx, spec, draft, issues, "pl-critic@3", tools)
