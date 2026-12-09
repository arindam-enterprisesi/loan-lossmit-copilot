"""The tool audit trail and the tools against the real database (plan step 4).

Every tool call an agent makes is written to ``agent_tool_calls`` (Feature Design 6.6, Audit Store)
with the IDs and parameters it was asked with, a short summary and the evidence it returned, never
document text. The tools that read stored results are checked against a dossier built from them.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import get_agents_config
from app.agents.dossier import UNDERWRITING_FEATURES, build_dossier
from app.agents.tool_loop import tool_call_recorder
from app.agents.tools import ToolContext, ToolOutput, execute, tools_for
from app.agents.tools.base import Executed
from app.db.enums import AgentRunName, AnalysisFeature
from app.db.models import AgentToolCall
from app.db.seed import seed
from app.llm.types import ToolCall, ToolResult
from app.rag.store import get_rag_store
from app.services import report_writer
from tests.db.test_agents import DANIEL, stored_assets
from tests.rag.fakes import lexical_store


@pytest.fixture(autouse=True)
async def seeded(session: AsyncSession) -> None:
    await seed(session, "demo-pass")


def done(
    name: str,
    arguments: dict[str, Any],
    *,
    summary: str = "",
    refs: tuple[str, ...] = (),
    error: str | None = None,
    duration_ms: int = 4,
) -> Executed:
    call = ToolCall("c1", name, arguments)
    output = None if error else ToolOutput(text="ok", summary=summary, evidence_refs=refs)
    return Executed(
        call=call,
        result=ToolResult("c1", error or "ok", is_error=error is not None),
        output=output,
        error=error,
        duration_ms=duration_ms,
        arguments=arguments,
    )


async def trail(session: AsyncSession, run_id: uuid.UUID) -> list[AgentToolCall]:
    rows = await session.execute(
        sa.select(AgentToolCall).where(AgentToolCall.run_id == run_id).order_by(AgentToolCall.seq)
    )
    return list(rows.scalars())


# --- the recorder ------------------------------------------------------------------------------


async def test_the_recorder_writes_each_call_with_who_asked_what_and_what_came_back(
    session: AsyncSession,
) -> None:
    run = await report_writer.start_run(session, DANIEL, AnalysisFeature.UNDERWRITING)
    record = tool_call_recorder(session, run, AgentRunName.GUIDELINE_RESEARCHER, scope="F2")

    await record(
        done(
            "search_passages",
            {"query": "large deposit", "source_set": "guidelines"},
            summary="2 passages: sample-a.dep.1, sample-a.dep.2",
            refs=("sample-a.dep.1", "sample-a.dep.2"),
            duration_ms=15,
        )
    )
    await record(done("get_passage", {"passage_id": "made.up"}, error="no passage with that ID"))

    first, second = await trail(session, run.id)
    assert (first.agent, first.scope, first.tool) == (
        AgentRunName.GUIDELINE_RESEARCHER,
        "F2",
        "search_passages",
    )
    assert first.arguments == {"query": "large deposit", "source_set": "guidelines"}
    assert first.result_summary == "2 passages: sample-a.dep.1, sample-a.dep.2"
    assert first.evidence_refs == ["sample-a.dep.1", "sample-a.dep.2"]
    assert (first.duration_ms, first.error) == (15, None)
    assert (second.tool, second.error, second.evidence_refs) == (
        "get_passage",
        "no passage with that ID",
        [],
    )


async def test_the_trail_shows_in_the_report_view_in_the_order_the_calls_ran(
    session: AsyncSession,
) -> None:
    run = await report_writer.start_run(session, DANIEL, AnalysisFeature.UNDERWRITING)
    record = tool_call_recorder(session, run, AgentRunName.WHATIF_ANALYST)

    for n in range(3):
        await record(done("what_if", {"loan_amount": str(300000 + n)}))

    assert [t.arguments["loan_amount"] for t in await trail(session, run.id)] == [
        "300000",
        "300001",
        "300002",
    ]


async def test_the_trail_of_a_search_says_how_it_ran(session: AsyncSession) -> None:
    run = await report_writer.start_run(session, DANIEL, AnalysisFeature.UNDERWRITING)
    record = tool_call_recorder(session, run, AgentRunName.GUIDELINE_RESEARCHER, scope="F1")
    searched = await execute(
        tools_for("search_passages"),
        ToolContext(
            session=session, case_id=DANIEL, config=get_agents_config(), store=lexical_store()
        ),
        ToolCall("c1", "search_passages", {"query": "overtime income"}),
    )

    await record(searched)

    [row] = await trail(session, run.id)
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
    done_ = await execute(
        tools_for("what_if"),
        context(session),
        ToolCall("c1", "what_if", {"loan_amount": "320000.00"}),
    )

    assert done_.result.is_error and "no finished asset analysis" in done_.result.content


async def test_lookup_reads_a_dossier_built_from_the_stored_results(session: AsyncSession) -> None:
    await stored_assets(session)
    dossier = await build_dossier(session, DANIEL, UNDERWRITING_FEATURES)

    found = await execute(
        tools_for("lookup_evidence"),
        context(session, dossier=dossier),
        ToolCall("c1", "lookup_evidence", {"ref": "assets.dti"}),
    )

    assert not found.result.is_error
    assert "44.70%" in found.result.content
    assert "(1,980.00 + 693.00) / 5,980.00 = 44.70%" in found.result.content
    assert found.output is not None and found.output.evidence_refs == ("assets.dti",)


async def test_the_wording_check_uses_the_numbers_the_dossier_allows(session: AsyncSession) -> None:
    await stored_assets(session)
    dossier = await build_dossier(session, DANIEL, UNDERWRITING_FEATURES)
    ctx = context(session, dossier=dossier, allowed_numbers=dossier.allowed_numbers())

    ok = await execute(
        tools_for("check_wording"),
        ctx,
        ToolCall("c1", "check_wording", {"text": "DTI is 44.70% and the shortfall is 27,273.68."}),
    )
    bad = await execute(
        tools_for("check_wording"),
        ctx,
        ToolCall("c2", "check_wording", {"text": "DTI is 41.30%."}),
    )

    assert ok.output is not None and ok.output.data["unverified_figures"] == []
    assert bad.output is not None and bad.output.data["unverified_figures"] == ["41.30"]
