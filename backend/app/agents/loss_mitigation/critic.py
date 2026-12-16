"""The loss mitigation Critic: an agent with tools that checks the draft against its evidence.

    prompt       lm-critic@2
    tools        lookup_evidence, check_wording, get_hardship_profile, check_option_claims
    answer       a ``CriticVerdict``; the code checks ran first and are never overruled

It is the report graph's ``ReportContext.critic``. Everything it reads that came from the case goes
through ``clean_text``. No words of the hardship letter reach it: the profile tool returns
categories and line IDs only (Feature Design 7.7).
"""

from __future__ import annotations

import json
from typing import Any

from app.agents.common.context import fit
from app.agents.common.draft import DraftSpec
from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.state import AgentResult, ReportContext
from app.agents.tools import (
    check_option_claims,
    check_wording,
    get_hardship_profile,
    lookup_evidence,
)
from app.db.enums import AgentRunName
from app.llm.tasks import clean_text
from app.prompts.schemas.reports import CriticVerdict

PROMPT_ID = "lm-critic@2"


async def critic_work(
    ctx: ReportContext, spec: DraftSpec, draft: dict[str, Any], issues: list[dict[str, str]]
) -> AgentResult:
    """The Critic's reading check with tools. The code checks ran first and are never overruled:
    a "pass" with code issues is a "fix"."""
    checks = "\n".join(clean_text(f"- {i['where']}: {i['problem']}") for i in issues) or "(none)"
    agent, user = make_agent(
        "critic",
        PROMPT_ID,
        {
            "evidence": fit(spec.evidence, ctx.config.context.max_block_chars),
            "code_checks": checks,
            "draft": clean_text(json.dumps(draft)),
        },
        [lookup_evidence, check_wording, get_hardship_profile, check_option_claims],
        CriticVerdict,
        max_steps=ctx.config.tools.steps_for("critic"),
        max_calls_per_turn=ctx.config.tools.max_calls_per_step,
    )
    result = await run_agent(
        agent, user, ctx.tool_context(AgentRunName.CRITIC, allowed_numbers=set(spec.allowed))
    )
    verdict = result.output.model_dump(mode="json")
    if issues and verdict["verdict"] == "pass":
        verdict["verdict"] = "fix"  # code checks are never overruled
    verdict["code_checks"] = issues
    verdict["tool_calls"] = result.usage.tool_calls
    return verdict, result.info
