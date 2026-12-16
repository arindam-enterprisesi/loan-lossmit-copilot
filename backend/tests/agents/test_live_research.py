"""Real model calls for the agentic research. Run with ``uv run pytest -m live``; each provider
skips without credentials.

They check what fakes cannot: that a real model follows the Supervisor and guideline-researcher
prompts, asks for the tools, and returns the schema, and that everything it cites survives the same
code checks the report relies on.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langchain.tools import ToolRuntime, tool

from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.research import validate_guideline_note
from app.agents.config import get_agents_config
from app.agents.tools import ToolContext, ToolOutput, get_passage, search_passages
from app.agents.underwriting.guideline_researcher import AskGuidelineResearcher
from app.agents.underwriting.whatif_analyst import AskWhatIfAnalyst
from app.llm.models import get_model
from app.prompts.schemas.research import GuidelineResearchNote
from app.rag.store import get_rag_store
from tests.llm.test_live_providers import PROVIDERS

FINDINGS = (
    "- F1 | significant | AL-W101 | A deposit of 8,000.00 on 2026-07-12 has no documented source.\n"
    "- F2 | attention | DI-W701 | Incomplete: page 3 of the August 2026 statement is missing."
)


def stub_context() -> ToolContext:
    return ToolContext(
        session=cast(Any, SimpleNamespace()),  # the stubs and the guideline tools never touch it
        case_id=uuid.uuid4(),
        config=get_agents_config(),
        store=get_rag_store(),
    )


@pytest.mark.live
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_the_supervisor_hands_the_findings_to_its_sub_agents(provider: str) -> None:
    asked: list[tuple[str, list[str]]] = []

    @tool("ask_guideline_researcher", args_schema=AskGuidelineResearcher)
    async def ask_guideline_researcher(
        findings: list[str], ask: str, runtime: ToolRuntime[ToolContext]
    ) -> str:
        """Ask the guideline researcher what the guidelines say about a topic, for some findings."""
        asked.append(("guideline_researcher", findings))
        return f"Guideline researcher for {', '.join(findings)}: 1 passages cited, 0 gaps noted."

    @tool("ask_whatif_analyst", args_schema=AskWhatIfAnalyst)
    async def ask_whatif_analyst(
        findings: list[str], ask: str, runtime: ToolRuntime[ToolContext]
    ) -> str:
        """Ask the what-if analyst how the stored ratios would move if something changed."""
        asked.append(("whatif_analyst", findings))
        return f"What-if analyst for {', '.join(findings)}: 1 scenarios kept, 0 removed."

    @tool("coverage", response_format="content_and_artifact")
    async def coverage(runtime: ToolRuntime[ToolContext]) -> tuple[str, ToolOutput]:
        """List the findings that were researched and still have no supporting guideline passage."""
        return (
            "Every researched finding has a supporting passage. Tasks left: 2 of 4.",
            ToolOutput(),
        )

    config = get_agents_config()
    agent, user = make_agent(
        "supervisor",
        "supervisor@2",
        {"findings": FINDINGS},
        [ask_guideline_researcher, ask_whatif_analyst, coverage],
        model=get_model("supervisor", provider),
        max_steps=config.tools.steps_for("supervisor"),
        max_calls_per_turn=config.graph.max_research_tasks + 1,
    )

    await run_agent(agent, user, stub_context())

    assert asked, "the Supervisor never called a sub-agent"
    assert {f for _, who in asked for f in who} <= {"F1", "F2"}


@pytest.mark.live
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_a_guideline_researcher_searches_reads_and_cites_only_what_it_found(
    provider: str,
) -> None:
    store = get_rag_store()
    ctx = stub_context()
    config = get_agents_config()
    agent, user = make_agent(
        "guideline_researcher",
        "guideline-researcher@2",
        {
            "task": "Which large deposits need a documented source?",
            "finding": FINDINGS.splitlines()[0],
        },
        [search_passages, get_passage],
        GuidelineResearchNote,
        model=get_model("guideline_researcher", provider),
        max_steps=config.tools.steps_for("guideline_researcher"),
        max_calls_per_turn=config.tools.max_calls_per_step,
    )

    result = await run_agent(agent, user, ctx)

    assert ctx.usage.tool_calls, "the model never used a tool"
    assert ctx.retrieved, "the search found nothing to read"
    kept, removed = validate_guideline_note(result.output, retrieved=ctx.retrieved, store=store)
    assert kept["references"], (result.output, removed)
    assert {r["passage_id"] for r in kept["references"]} <= ctx.retrieved
