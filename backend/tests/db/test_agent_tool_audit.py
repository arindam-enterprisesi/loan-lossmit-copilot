"""The tool audit trail and the tools against the real database.

Every tool call an agent makes is written to ``agent_tool_calls`` (Feature Design 6.6, Audit Store)
with the IDs and parameters it was asked with, a short summary and the evidence it returned, never
document text. The middleware writes the row (``app.agents.middleware``); here an agent runs on a
scripted model against the real database. The tools that read stored results are checked against a
dossier built from them.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.dossier import UNDERWRITING_FEATURES, build_dossier
from app.agents.common.invoke import make_agent, run_agent
from app.agents.config import get_agents_config
from app.agents.tools import (
    ToolContext,
    ToolError,
    check_wording,
    get_passage,
    lookup_evidence,
    search_passages,
    what_if,
)
from app.db.enums import AgentRunName, AnalysisFeature
from app.db.models import AgentToolCall
from app.db.seed import seed
from app.rag.store import get_rag_store
from app.services import report_writer
from tests.agents.fakes import Said, call, reply, script
from tests.agents.test_tools import run
from tests.db.test_agents import DANIEL, stored_assets
from tests.rag.fakes import lexical_store


@pytest.fixture(autouse=True)
async def seeded(session: AsyncSession) -> None:
    await seed(session, "demo-pass")


async def trail(session: AsyncSession, run_id: uuid.UUID) -> list[AgentToolCall]:
    rows = await session.execute(
        sa.select(AgentToolCall).where(AgentToolCall.run_id == run_id).order_by(AgentToolCall.seq)
    )
    return list(rows.scalars())


# --- the audit row -----------------------------------------------------------------------------


async def agent_run(
    session: AsyncSession,
    run_row: Any,
    agent: AgentRunName,
    tools: list[Any],
    turns: list[Any],
    **ctx: Any,
) -> ToolContext:
    """Run a small agent whose model asks for the given tool calls, then answers."""
    model = script(*turns, reply('{"answer": "done"}'))
    agent_, user = make_agent(
        agent.value,
        "whatif-analyst@2",
        {"task": "try it", "finding": "F2"},
        tools,
        Said,
        model=model,
        max_steps=3,
        max_calls_per_turn=3,
    )
    tool_ctx = ToolContext(
        session=session,
        case_id=DANIEL,
        config=get_agents_config(),
        store=ctx.pop("store", get_rag_store()),
        run=run_row,
        agent=agent,
        scope=ctx.pop("scope", None),
        **ctx,
    )
    await run_agent(agent_, user, tool_ctx)
    return tool_ctx


async def test_the_middleware_writes_each_call_with_who_asked_what_and_what_came_back(
    session: AsyncSession,
) -> None:
    run_row = await report_writer.start_run(session, DANIEL, AnalysisFeature.UNDERWRITING)

    await agent_run(
        session,
        run_row,
        AgentRunName.GUIDELINE_RESEARCHER,
        [search_passages, get_passage],
        [
            reply(
                calls=[
                    call("search_passages", {"query": "large deposit", "source_set": "guidelines"}),
                    call("get_passage", {"passage_id": "made.up"}),
                ]
            )
        ],
        scope="F2",
        store=lexical_store(),
    )

    first, second = await trail(session, run_row.id)
    assert (first.agent, first.scope, first.tool) == (
        AgentRunName.GUIDELINE_RESEARCHER,
        "F2",
        "search_passages",
    )
    assert first.arguments["query"] == "large deposit"
    assert first.result_summary is not None and first.error is None
    assert first.duration_ms is not None
    assert (second.tool, second.evidence_refs) == ("get_passage", [])
    assert second.error is not None and "made.up" not in second.error  # the ID is not echoed


async def test_the_trail_keeps_the_order_the_calls_ran_in(session: AsyncSession) -> None:
    run_row = await report_writer.start_run(session, DANIEL, AnalysisFeature.UNDERWRITING)
    turns = [reply(calls=[call("what_if", {"loan_amount": str(300000 + n)})]) for n in range(3)]

    await agent_run(session, run_row, AgentRunName.WHATIF_ANALYST, [what_if], turns)

    assert [t.arguments["loan_amount"] for t in await trail(session, run_row.id)] == [
        "300000",
        "300001",
        "300002",
    ]


async def test_the_trail_of_a_search_says_how_it_ran(session: AsyncSession) -> None:
    run_row = await report_writer.start_run(session, DANIEL, AnalysisFeature.UNDERWRITING)

    await agent_run(
        session,
        run_row,
        AgentRunName.GUIDELINE_RESEARCHER,
        [search_passages],
        [reply(calls=[call("search_passages", {"query": "overtime income"})])],
        scope="F1",
        store=lexical_store(),
    )

    [row] = await trail(session, run_row.id)
    assert row.result_summary is not None
    assert "[keyword_only: disabled]: " in row.result_summary and "words " in row.result_summary
    assert "overtime" not in row.result_summary.lower()


# --- the tools against real stored results -----------------------------------------------------


def context(session: AsyncSession, **changes: Any) -> ToolContext:
    values: dict[str, Any] = {
        "session": session,
        "case_id": DANIEL,
        "config": get_agents_config(),
        "store": get_rag_store(),
    }
    values.update(changes)
    return ToolContext(**values)


async def test_what_if_on_a_case_with_no_finished_asset_analysis_says_so(
    session: AsyncSession,
) -> None:
    with pytest.raises(ToolError, match="no finished asset analysis"):
        await run(what_if, context(session), loan_amount="320000.00")


async def test_lookup_reads_a_dossier_built_from_the_stored_results(session: AsyncSession) -> None:
    await stored_assets(session)
    dossier = await build_dossier(session, DANIEL, UNDERWRITING_FEATURES)

    found = await run(lookup_evidence, context(session, dossier=dossier), ref="assets.dti")

    assert "44.70%" in found.text
    assert "(1,980.00 + 693.00) / 5,980.00 = 44.70%" in found.text
    assert found.output.evidence_refs == ("assets.dti",)


async def test_the_wording_check_uses_the_numbers_the_dossier_allows(session: AsyncSession) -> None:
    await stored_assets(session)
    dossier = await build_dossier(session, DANIEL, UNDERWRITING_FEATURES)
    ctx = context(session, dossier=dossier, allowed_numbers=dossier.allowed_numbers())

    ok = await run(check_wording, ctx, text="DTI is 44.70% and the shortfall is 27,273.68.")
    bad = await run(check_wording, ctx, text="DTI is 41.30%.")

    assert ok.output.data["unverified_figures"] == []
    assert bad.output.data["unverified_figures"] == ["41.30"]
