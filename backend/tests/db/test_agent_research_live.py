"""The whole agentic underwriting copilot with a real model (plan step 5).

Run with ``uv run pytest -m live tests/db/test_agent_research_live.py``; it needs the default
provider's credentials (``config/llm.yaml``: Bedrock) and the test database. It runs Daniel's seeded
case end to end: the Supervisor plans, the sub-agents use their tools, the Writer drafts and the
Critic checks with tools. What it asserts is what must hold whatever the model says: every
reference resolves, no decision wording reaches the report, every tool call is in the audit trail
and the report completes.
"""

from __future__ import annotations

import json
import re

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.underwriting import run_underwriting
from app.db.enums import AgentRunName
from app.db.seed import seed
from app.llm.config import load_llm_config
from app.llm.gateway import Gateway, default_adapters
from app.rag.store import get_rag_store
from app.services import reports
from tests.db.test_agents import DANIEL, stored_assets
from tests.llm.test_live_providers import CREDENTIALS

BLOCKED = re.compile(
    r"\b(approv\w*|den(y|ied|ies|ial)|offer\w*|eligib\w*|qualif(y|ies|ied))\b", re.I
)


@pytest.mark.live
@pytest.mark.skipif(not CREDENTIALS["bedrock"](), reason="no bedrock credentials")
async def test_the_agentic_copilot_writes_a_checked_report_with_a_real_model(
    session: AsyncSession,
) -> None:
    await seed(session, "demo-pass")
    await stored_assets(session)
    gateway = Gateway(default_adapters(), load_llm_config())

    report = await run_underwriting(session, DANIEL, gateway=gateway)
    view = await reports.load_report_view(session, report)

    print("\nagents:", [(a.agent.value, a.status.value) for a in view.agent_runs])
    print("tools:", [(t.agent.value, t.tool, t.scope, t.error) for t in view.agent_tool_calls])
    print("failed:", report.guardrail_results["agents_failed"])
    print("removed:", report.guardrail_results.get("research", {}).get("removed"))
    print("references:", [r["passage_id"] for r in report.sections["guideline_references"]])
    print("what if:", report.sections.get("what_if_scenarios"))
    print("critic:", report.guardrail_results.get("critic_verdict"))

    # The report completes, with code-built findings and the agents that ran in the run log.
    assert view.findings and report.source.value == "agents"
    assert AgentRunName.SUPERVISOR in {a.agent for a in view.agent_runs}
    # Every guideline reference is a real passage a tool returned (the checks guarantee it).
    store = get_rag_store()
    assert all(store.passage(r["passage_id"]) for r in report.sections["guideline_references"])
    # Rule 3: no decision wording anywhere in what the agents wrote.
    written = json.dumps(
        {k: v for k, v in report.sections.items() if k != "note"}
        | {"c": [c.text for c in view.conditions]}
    )
    assert not BLOCKED.search(written), BLOCKED.findall(written)
    # Every tool call the agents made is in the audit trail, with no document text in it.
    assert view.agent_tool_calls
    assert all(len(json.dumps(t.arguments)) < 600 for t in view.agent_tool_calls)
