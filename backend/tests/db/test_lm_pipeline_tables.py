"""The loss mitigation pipeline's tables (migration 0035).

A stage record says what a stage of a case did, for which inputs, and what came out of it. Records
are only added: the newest by ``seq`` is the stage's current one. A report annotation is a person's
note beside a report section; the report text is never edited. Both take their case's tenant from
the row's case and sit behind the same tenant policy as the rest of the case.
"""

from __future__ import annotations

import asyncio
import uuid

import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.enums import (
    AgentName,
    AgentRunName,
    AnalysisFeature,
    CaseStageOutcome,
    ConfigKind,
    PipelineStage,
    ReportSection,
)
from tests.db.conftest import alembic_config, expect_db_error
from tests.db.test_reset_demo import query
from tests.db.test_row_level_security import _as_ordinary_role, _as_tenant, _case, _tenant

NEW_TABLES = ("case_stage_records", "report_annotations")
FINGERPRINT = "a" * 64

RUN = "INSERT INTO analysis_runs (case_id, feature) VALUES (:c, :f) RETURNING id"
STAGE = (
    "INSERT INTO case_stage_records (case_id, pipeline_run_id, stage, outcome, input_fingerprint) "
    "VALUES (:c, :r, :s, :o, :f) RETURNING id"
)
REPORT = (
    "INSERT INTO reports (case_id, run_id, kind, version, sections) "
    "VALUES (:c, :r, 'lm_recommendation', 1, '{}'::jsonb) RETURNING id"
)
NOTE = (
    "INSERT INTO report_annotations (case_id, report_id, section, text, created_by) "
    "VALUES (:c, :r, :s, 'checked against the statement', :u) RETURNING id"
)


async def _run(conn: AsyncConnection, case: uuid.UUID, feature: str) -> uuid.UUID:
    return (await conn.execute(sa.text(RUN), {"c": case, "f": feature})).scalar_one()


async def _stage(
    conn: AsyncConnection, case: uuid.UUID, run: uuid.UUID | None, **change: str
) -> uuid.UUID:
    values = {"c": case, "r": run, "s": "intake", "o": "done", "f": FINGERPRINT, **change}
    return (await conn.execute(sa.text(STAGE), values)).scalar_one()


def execute(url: str, sql: str) -> None:
    """One statement, committed."""

    async def run() -> None:
        engine = create_async_engine(url, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(sa.text(sql))
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_the_closed_sets_of_the_pipeline() -> None:
    assert [s.value for s in PipelineStage] == [
        "intake",
        "documents",
        "hardship_reading",
        "budget",
        "confirmation",
        "rules",
        "research",
        "report",
    ]
    assert [o.value for o in CaseStageOutcome] == ["done", "waiting", "blocked", "failed"]
    assert [s.value for s in ReportSection] == [
        "waterfall",
        "lender_view",
        "borrower_situation",
        "options",
        "missing_information",
        "compliance_points",
        "items_for_human_review",
    ]
    assert {"lm_pipeline", "lm_communication"} <= {f.value for f in AnalysisFeature}
    assert {"regulation_researcher", "communications_drafter"} <= {a.value for a in AgentRunName}
    assert [a.value for a in AgentName] == ["researcher", "writer", "critic"]
    assert ConfigKind.PIPELINE_SETTINGS.value == "pipeline_settings"


async def test_a_stage_record_is_kept_with_a_pass_or_without_one(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    run = await _run(conn, case_id, "lm_pipeline")
    await _stage(conn, case_id, run)
    await _stage(conn, case_id, None, o="blocked")  # written by a refresh outside a pass

    rows = (
        await conn.execute(
            sa.text("SELECT outcome, detail, seq, created_by FROM case_stage_records ORDER BY seq")
        )
    ).all()
    assert [(r.outcome, r.detail, r.created_by) for r in rows] == [
        ("done", {}, None),
        ("blocked", {}, None),
    ]
    assert rows[0].seq < rows[1].seq  # the order records were written in, within one transaction


async def test_a_stage_record_refuses_unknown_values(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    good = {"c": case_id, "r": None, "s": "intake", "o": "done", "f": FINGERPRINT}
    for change in ({"s": "decision"}, {"o": "approved"}, {"f": None}):
        await expect_db_error(conn, STAGE, **{**good, **change})


async def test_the_new_names_are_accepted(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    run = await _run(conn, case_id, "lm_communication")
    for agent in ("regulation_researcher", "communications_drafter"):
        await conn.execute(
            sa.text(
                "INSERT INTO agent_runs (run_id, agent, status, skills) "
                "VALUES (:r, :a, 'succeeded', '[\"regx-complete-application@1\"]'::jsonb)"
            ),
            {"r": run, "a": agent},
        )
        await conn.execute(
            sa.text(
                "INSERT INTO agent_tool_calls (run_id, agent, tool) VALUES (:r, :a, 'get_passage')"
            ),
            {"r": run, "a": agent},
        )
    await conn.execute(
        sa.text(
            "INSERT INTO config_versions (kind, name, version, label, content_hash) "
            "VALUES ('pipeline_settings', 'lm_pipeline', '1', 'illustrative', :h)"
        ),
        {"h": FINGERPRINT},
    )
    # The relational form of a run's settings lists the new kind too (its trigger).
    await conn.execute(
        sa.text("UPDATE analysis_runs SET config_versions = CAST(:v AS jsonb) WHERE id = :r"),
        {
            "r": run,
            "v": '{"pipeline_settings": {"name": "lm_pipeline", "version": "1", '
            f'"hash": "{FINGERPRINT}"}}}}',
        },
    )
    kinds = await conn.scalar(
        sa.text("SELECT array_agg(kind) FROM analysis_run_config_versions WHERE run_id = :r"),
        {"r": run},
    )
    assert kinds == ["pipeline_settings"]


async def test_an_annotation_names_a_known_section_and_goes_with_its_report(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    run = await _run(conn, case_id, "lm_recommendation")
    report = (await conn.execute(sa.text(REPORT), {"c": case_id, "r": run})).scalar_one()
    await conn.execute(sa.text(NOTE), {"c": case_id, "r": report, "s": "options", "u": user_id})

    await expect_db_error(conn, NOTE, c=case_id, r=report, s="verdict", u=user_id)

    await conn.execute(sa.text("DELETE FROM reports WHERE id = :r"), {"r": report})
    assert await conn.scalar(sa.text("SELECT count(*) FROM report_annotations")) == 0


async def test_the_new_rows_take_their_cases_tenant_and_are_hidden_from_other_tenants(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    mine, theirs = await _tenant(conn, "mine"), await _tenant(conn, "theirs")
    case = await _case(conn, user_id, "LM-0901", mine)
    run = await _run(conn, case, "lm_recommendation")
    report = (await conn.execute(sa.text(REPORT), {"c": case, "r": run})).scalar_one()
    await _stage(conn, case, None)
    await conn.execute(sa.text(NOTE), {"c": case, "r": report, "s": "options", "u": user_id})
    for table in NEW_TABLES:
        assert await conn.scalar(sa.text(f"SELECT tenant_id FROM {table}")) == mine, table

    await _as_ordinary_role(conn)
    await _as_tenant(conn, theirs)
    for table in NEW_TABLES:
        assert await conn.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 0, table
    await _as_tenant(conn, mine)
    for table in NEW_TABLES:
        assert await conn.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 1, table


def test_the_migration_can_be_undone_and_redone_with_rows_present(fresh_db_url: str) -> None:
    config = alembic_config(fresh_db_url)
    command.upgrade(config, "head")
    user, case, run = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for statement in (
        "INSERT INTO users (id, username, name, role, password_hash) "
        f"VALUES ('{user}', 'u', 'U', 'loss_mitigation', 'x') RETURNING id",
        "INSERT INTO cases (id, case_ref, pillar, title, created_by) "
        f"VALUES ('{case}', 'LM-0900', 'loss_mitigation', 't', '{user}') RETURNING id",
        "INSERT INTO analysis_runs (id, case_id, feature) "
        f"VALUES ('{run}', '{case}', 'lm_pipeline') RETURNING id",
        "INSERT INTO agent_runs (run_id, agent, status) "
        f"VALUES ('{run}', 'communications_drafter', 'succeeded') RETURNING id",
        "INSERT INTO case_stage_records (case_id, stage, outcome, input_fingerprint) "
        f"VALUES ('{case}', 'intake', 'done', '{FINGERPRINT}') RETURNING id",
    ):
        execute(fresh_db_url, statement)
    command.downgrade(config, "0034")
    left = query(fresh_db_url, "SELECT count(*) AS n FROM analysis_runs")
    assert left[0].n == 0  # rows that carry a new value cannot exist under the old CHECK
    command.upgrade(config, "head")
