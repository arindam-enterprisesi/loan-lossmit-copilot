"""The Writer and the classic Critic: agents with no tools, one schema-checked answer each.

Both are plain ``create_agent`` calls through ``make_agent``. The Writer's prompt, model and checks
come from the pillar's ``DraftSpec``. A pillar with a tool-using Critic supplies its own
(``ReportContext.critic``); this one is for the fixed-questions path, where the Critic has no tools.
"""

from __future__ import annotations

import json
from typing import Any

from app.agents.common.draft import DraftSpec
from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.state import AgentResult, ReportContext
from app.db.enums import AgentRunName
from app.prompts.schemas.reports import CriticVerdict


async def write_work(ctx: ReportContext, spec: DraftSpec, fixes: str) -> AgentResult:
    agent, user = make_agent(
        spec.task,
        spec.prompt_id,
        spec.variables(fixes),
        [],
        spec.output_model,
        max_steps=1,
        max_calls_per_turn=1,
    )
    result = await run_agent(agent, user, ctx.tool_context(AgentRunName.WRITER))
    return result.output.model_dump(mode="json"), result.info


async def classic_critic_work(
    ctx: ReportContext, spec: DraftSpec, draft: dict[str, Any], issues: list[dict[str, str]]
) -> AgentResult:
    """The Critic's reading check without tools. The code checks ran first and are never
    overruled: a "pass" with code issues is a "fix"."""
    checks = "\n".join(f"- {i['where']}: {i['problem']}" for i in issues) or "(none)"
    agent, user = make_agent(
        "critic",
        "critic@1",
        {"evidence": spec.evidence, "code_checks": checks, "draft": json.dumps(draft, indent=1)},
        [],
        CriticVerdict,
        max_steps=1,
        max_calls_per_turn=1,
    )
    result = await run_agent(agent, user, ctx.tool_context(AgentRunName.CRITIC))
    verdict = result.output.model_dump(mode="json")
    if issues and verdict["verdict"] == "pass":
        verdict["verdict"] = "fix"  # code checks are never overruled
    verdict["code_checks"] = issues
    return verdict, result.info
