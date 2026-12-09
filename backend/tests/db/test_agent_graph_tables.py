"""The agent graph's tables (migration 0033): sub-agent names, the tool-call log and checkpoints.

Run log, tool calls and checkpoints all hang off an ``analysis_runs`` row. Each inherits its case
and tenant from that run (a trigger), goes when the run goes, and is behind the same tenant policy
as the other case-scoped tables. A checkpoint is the graph's short-term memory for one run: state
that lets a stopped run carry on. Nothing here decides anything (rule 3).
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.enums import AgentName, AgentRunName
from tests.db.conftest import expect_db_error
from tests.db.test_row_level_security import _as_ordinary_role, _as_tenant, _case, _tenant

RUN = "INSERT INTO analysis_runs (case_id, feature) VALUES (:c, 'underwriting') RETURNING id"
AGENT_RUN = "INSERT INTO agent_runs (run_id, agent, status) VALUES (:r, :a, 'succeeded')"
TOOL_CALL = (
    "INSERT INTO agent_tool_calls (run_id, agent, scope, tool, arguments) "
    "VALUES (:r, :a, 'F1', 'search_passages', '{\"query\": \"large deposit\"}')"
)
CHECKPOINT = (
    "INSERT INTO agent_checkpoints (run_id, checkpoint_ns, checkpoint_id, checkpoint) "
    "VALUES (:r, :ns, :id, '\\x01')"
)
WRITE = (
    "INSERT INTO agent_checkpoint_writes "
    "(run_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, blob) "
    "VALUES (:r, '', 'c1', :t, :i, 'research', '\\x02')"
)
AGENT_TABLES = ("agent_runs", "agent_tool_calls", "agent_checkpoints", "agent_checkpoint_writes")


async def _run(conn: AsyncConnection, case: uuid.UUID) -> uuid.UUID:
    return (await conn.execute(sa.text(RUN), {"c": case})).scalar_one()


async def _fill_every_table(conn: AsyncConnection, run: uuid.UUID) -> None:
    await conn.execute(sa.text(AGENT_RUN), {"r": run, "a": "writer"})
    await conn.execute(sa.text(TOOL_CALL), {"r": run, "a": "guideline_researcher"})
    await conn.execute(sa.text(CHECKPOINT), {"r": run, "ns": "", "id": "c1"})
    await conn.execute(sa.text(WRITE), {"r": run, "t": "t1", "i": 0})


# --- the agent names ---------------------------------------------------------------------------


def test_the_rerun_names_stay_three_and_the_run_log_names_add_the_sub_agents() -> None:
    assert [a.value for a in AgentName] == ["researcher", "writer", "critic"]
    assert {a.value for a in AgentRunName} == {
        "researcher",
        "writer",
        "critic",
        "supervisor",
        "guideline_researcher",
        "whatif_analyst",
        "regulation_researcher",
        "communications_drafter",
    }
    # A rerun name is always a valid run log name (the same string).
    assert {a.value for a in AgentName} <= {a.value for a in AgentRunName}


async def test_the_run_log_accepts_the_sub_agents_and_still_refuses_unknown_names(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    run = await _run(conn, case_id)
    for agent in AgentRunName:
        await conn.execute(sa.text(AGENT_RUN), {"r": run, "a": agent.value})
    await expect_db_error(conn, AGENT_RUN, r=run, a="planner")
    await expect_db_error(conn, TOOL_CALL, r=run, a="planner")


# --- run, case and tenant ----------------------------------------------------------------------


async def test_every_agent_row_inherits_the_runs_case_and_tenant(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    tenant = await _tenant(conn, "A")
    case = await _case(conn, user_id, "LP-9301", tenant)
    run = await _run(conn, case)
    await _fill_every_table(conn, run)
    for table in AGENT_TABLES:
        row = (
            await conn.execute(
                sa.text(f"SELECT case_id, tenant_id FROM {table} WHERE run_id = :r"), {"r": run}
            )
        ).first()
        assert row is not None, table
        assert (row.case_id, row.tenant_id) == (case, tenant), table


async def test_a_case_with_no_tenant_gives_rows_with_no_tenant(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    run = await _run(conn, case_id)
    await _fill_every_table(conn, run)
    for table in AGENT_TABLES:
        row = (
            await conn.execute(
                sa.text(f"SELECT case_id, tenant_id FROM {table} WHERE run_id = :r"), {"r": run}
            )
        ).one()
        assert (row.case_id, row.tenant_id) == (case_id, None), table


async def test_the_rows_go_when_the_run_goes(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    run = await _run(conn, case_id)
    await _fill_every_table(conn, run)
    await conn.execute(sa.text("DELETE FROM analysis_runs WHERE id = :r"), {"r": run})
    for table in AGENT_TABLES:
        count = await conn.scalar(sa.text(f"SELECT count(*) FROM {table}"))
        assert count == 0, table


# --- the tenant policy -------------------------------------------------------------------------


async def test_a_tenant_never_sees_another_tenants_agent_rows(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    a, b = await _tenant(conn, "A"), await _tenant(conn, "B")
    run_a = await _run(conn, await _case(conn, user_id, "LP-9302", a))
    run_b = await _run(conn, await _case(conn, user_id, "LP-9303", b))
    for run in (run_a, run_b):
        await _fill_every_table(conn, run)
    await _as_ordinary_role(conn)

    for table in AGENT_TABLES:
        await _as_tenant(conn, None)  # a worker job: no tenant set, nothing filtered
        assert await conn.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 2, table
        await _as_tenant(conn, a)
        rows = await conn.execute(sa.text(f"SELECT run_id FROM {table}"))
        assert {r[0] for r in rows} == {run_a}, table
        await _as_tenant(conn, b)
        rows = await conn.execute(sa.text(f"SELECT run_id FROM {table}"))
        assert {r[0] for r in rows} == {run_b}, table


async def test_a_tenant_cannot_write_agent_rows_for_another_tenants_run(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    a, b = await _tenant(conn, "A"), await _tenant(conn, "B")
    run_b = await _run(conn, await _case(conn, user_id, "LP-9304", b))
    await _as_ordinary_role(conn)
    await _as_tenant(conn, a)
    # The run is B's, so it is invisible to A and the row's inherited tenant would be B's.
    await expect_db_error(conn, TOOL_CALL, r=run_b, a="guideline_researcher")


# --- the tool-call log and checkpoints ---------------------------------------------------------


async def test_a_tool_call_keeps_what_was_asked_and_the_evidence_it_returned(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    run = await _run(conn, case_id)
    await conn.execute(
        sa.text(
            "INSERT INTO agent_tool_calls (run_id, agent, tool, arguments, result_summary, "
            "evidence_refs, duration_ms) VALUES (:r, 'whatif_analyst', 'what_if', "
            "'{\"drop_obligations\": [\"car loan\"]}', 'ratio recomputed', "
            "ARRAY['assets.dti'], 12)"
        ),
        {"r": run},
    )
    row = (
        await conn.execute(
            sa.text("SELECT tool, arguments, evidence_refs, duration_ms FROM agent_tool_calls")
        )
    ).one()
    assert row.tool == "what_if"
    assert row.arguments == {"drop_obligations": ["car loan"]}
    assert row.evidence_refs == ["assets.dti"]
    await expect_db_error(
        conn,
        "INSERT INTO agent_tool_calls (run_id, agent, tool, duration_ms) "
        "VALUES (:r, 'critic', 'lookup_evidence', -1)",
        r=run,
    )


async def test_a_checkpoint_is_one_row_per_run_namespace_and_id(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    run = await _run(conn, case_id)
    await conn.execute(sa.text(CHECKPOINT), {"r": run, "ns": "", "id": "c1"})
    await conn.execute(sa.text(CHECKPOINT), {"r": run, "ns": "", "id": "c2"})  # the next step
    await conn.execute(sa.text(CHECKPOINT), {"r": run, "ns": "sub", "id": "c1"})  # a sub-graph
    await expect_db_error(conn, CHECKPOINT, r=run, ns="", id="c1")
    await conn.execute(sa.text(WRITE), {"r": run, "t": "t1", "i": 0})
    await conn.execute(sa.text(WRITE), {"r": run, "t": "t1", "i": 1})
    await expect_db_error(conn, WRITE, r=run, t="t1", i=1)


async def test_token_counts_are_never_negative(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    run = await _run(conn, case_id)
    ok = "INSERT INTO agent_runs (run_id, agent, status, input_tokens, output_tokens) "
    await conn.execute(sa.text(ok + "VALUES (:r, 'writer', 'succeeded', 1200, 340)"), {"r": run})
    await expect_db_error(conn, ok + "VALUES (:r, 'critic', 'succeeded', -1, 0)", r=run)
