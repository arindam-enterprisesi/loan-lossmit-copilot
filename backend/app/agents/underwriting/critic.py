"""Underwriting's Critic: it checks the draft against its evidence, and may look up evidence and
run the wording checks with tools.

    system prompt   critic@3
    tools           lookup_evidence, check_wording
    answer          CriticVerdict

The code checks ran first and are never overruled: a "pass" with code issues is a "fix". It is the
pillar's ``CriticWork`` (``ReportContext.critic``). Everything it reads that came from the case
goes through ``clean_text``.
"""

from __future__ import annotations

import json
from typing import Any

from app.agents.common.context import fit
from app.agents.common.draft import DraftSpec
from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.state import AgentResult, ReportContext
from app.agents.tools import check_wording, lookup_evidence
from app.db.enums import AgentRunName
from app.llm.tasks import clean_text
from app.prompts.schemas.reports import CriticVerdict

AGENT = AgentRunName.CRITIC
PROMPT_ID = "critic@3"


async def critic_work(
    ctx: ReportContext, spec: DraftSpec, draft: dict[str, Any], issues: list[dict[str, str]]
) -> AgentResult:
    checks = "\n".join(clean_text(f"- {i['where']}: {i['problem']}") for i in issues) or "(none)"
    agent, user = make_agent(
        AGENT.value,
        PROMPT_ID,
        {
            "evidence": fit(spec.evidence, ctx.config.context.max_block_chars),
            "code_checks": checks,
            "draft": clean_text(json.dumps(draft)),
        },
        [lookup_evidence, check_wording],
        CriticVerdict,
        max_steps=ctx.config.tools.steps_for(AGENT.value),
        max_calls_per_turn=ctx.config.tools.max_calls_per_step,
    )
    tool_ctx = ctx.tool_context(AGENT, allowed_numbers=set(spec.allowed))
    result = await run_agent(agent, user, tool_ctx)
    verdict = result.output.model_dump(mode="json")
    if issues and verdict["verdict"] == "pass":
        verdict["verdict"] = "fix"  # code checks are never overruled
    verdict["code_checks"] = issues
    verdict["tool_calls"] = tool_ctx.usage.tool_calls
    return verdict, result.info
