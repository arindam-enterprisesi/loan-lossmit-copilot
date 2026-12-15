"""The Critic of the personal loan memo: an agent with two tools that reads the draft against its
evidence and returns it once with fixes (``CriticWork``, run by ``add_report_steps``' critic step).

Its tools are ``lookup_evidence`` (a stored figure or rule result by its ref) and ``check_wording``
(the same code checks the guardrails run). The code checks ran first and are never overruled: a
"pass" with code issues is a "fix". Everything it reads that came from the case goes through
``clean_text`` (rule 5).
"""

from __future__ import annotations

import json
from typing import Any

from app.agents.common.context import fit
from app.agents.common.draft import DraftSpec
from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.state import AgentResult, ReportContext
from app.agents.tools.evidence import check_wording, lookup_evidence
from app.db.enums import AgentRunName
from app.llm.tasks import clean_text
from app.prompts.schemas.reports import CriticVerdict

TASK = AgentRunName.CRITIC.value
PROMPT_ID = "pl-critic@4"


async def critic_work(
    ctx: ReportContext, spec: DraftSpec, draft: dict[str, Any], issues: list[dict[str, str]]
) -> AgentResult:
    checks = "\n".join(clean_text(f"- {i['where']}: {i['problem']}") for i in issues) or "(none)"
    tools = ctx.config.tools
    agent, user = make_agent(
        TASK,
        PROMPT_ID,
        {
            "evidence": fit(spec.evidence, ctx.config.context.max_block_chars),
            "code_checks": checks,
            "draft": clean_text(json.dumps(draft)),
        },
        [lookup_evidence, check_wording],
        CriticVerdict,
        max_steps=tools.steps_for(TASK),
        max_calls_per_turn=tools.max_calls_per_step,
    )
    own = ctx.tool_context(AgentRunName.CRITIC, allowed_numbers=set(spec.allowed))
    result = await run_agent(agent, user, own)
    verdict = result.output.model_dump(mode="json")
    if issues and verdict["verdict"] == "pass":
        verdict["verdict"] = "fix"  # code checks are never overruled
    verdict["code_checks"] = issues
    verdict["tool_calls"] = result.usage.tool_calls
    return verdict, result.info
