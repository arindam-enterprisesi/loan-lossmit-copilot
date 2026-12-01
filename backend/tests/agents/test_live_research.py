"""Real model calls for the agentic research (plan step 5). Run with ``uv run pytest -m live``;
each provider skips without credentials.

They check what fakes cannot: that a real model follows the Supervisor and guideline-researcher
prompts, asks for the tools, and returns the schema, and that everything it cites survives the same
code checks the report relies on.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.agents.config import get_agents_config
from app.agents.context import render_tool_results
from app.agents.research import validate_guideline_note, validate_plan
from app.agents.subagents import ANSWER_PHASE, NO_RESULTS_YET, TOOL_PHASE
from app.agents.tool_loop import run_tool_loop
from app.agents.tools import ToolContext, tools_for
from app.llm.config import load_llm_config
from app.llm.gateway import Gateway, default_adapters
from app.prompts.schemas.research import GuidelineResearchNote, SupervisorDecision
from app.rag.store import get_rag_store
from tests.llm.test_live_providers import PROVIDERS


@pytest.fixture(scope="module")
def gateway() -> Gateway:
    return Gateway(default_adapters(), load_llm_config())


FINDINGS = (
    "- F1 | significant | AL-W101 | A deposit of 8,000.00 on 2026-07-12 has no documented source.\n"
    "- F2 | attention | DI-W701 | Incomplete: page 3 of the August 2026 statement is missing."
)


@pytest.mark.live
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_the_supervisor_plans_research_for_the_findings(
    gateway: Gateway,
    provider: str,
) -> None:
    call = await gateway.run(
        "supervisor",
        "supervisor@1",
        {"findings": FINDINGS, "notes": "(no notes yet)", "round": 1},
        SupervisorDecision,
        provider=provider,
    )

    tasks, dropped = validate_plan(call.output, known={"F1", "F2"}, limit=6)
    assert tasks, (call.output, dropped)
    assert {f for t in tasks for f in t["findings"]} <= {"F1", "F2"}
    assert all(t["agent"] in ("guideline_researcher", "whatif_analyst") for t in tasks)


@pytest.mark.live
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_a_guideline_researcher_searches_reads_and_cites_only_what_it_found(
    gateway: Gateway,
    provider: str,
) -> None:
    store = get_rag_store()
    ctx = ToolContext(
        session=cast(Any, SimpleNamespace()),  # the guideline tools never touch it
        case_id=uuid.uuid4(),
        config=get_agents_config(),
        store=store,
    )
    variables = {
        "task": "Which large deposits need a documented source?",
        "finding": FINDINGS.splitlines()[0],
        "tool_results": NO_RESULTS_YET,
        "phase": TOOL_PHASE,
    }

    loop = await run_tool_loop(
        gateway=gateway,
        task="guideline_researcher",
        prompt_id="guideline-researcher@1",
        variables=variables,
        tools=tools_for("search_passages", "get_passage"),
        ctx=ctx,
        max_steps=6,
        provider=provider,
    )
    assert loop.executed, "the model never used a tool"
    assert loop.executed[0].call.name == "search_passages"
    assert ctx.retrieved, "the search found nothing to read"

    answer = await gateway.run(
        "guideline_researcher",
        "guideline-researcher@1",
        {
            **variables,
            "tool_results": render_tool_results(loop.executed, 6000),
            "phase": ANSWER_PHASE,
        },
        GuidelineResearchNote,
        provider=provider,
    )
    kept, removed = validate_guideline_note(answer.output, retrieved=ctx.retrieved, store=store)

    assert kept["references"], (answer.output, removed)
    assert {r["passage_id"] for r in kept["references"]} <= ctx.retrieved
