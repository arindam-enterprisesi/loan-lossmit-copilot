"""The real migration builds the schema the models describe, and can be undone."""

from __future__ import annotations

import asyncio

import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from tests.db.conftest import alembic_config

D1_TABLES = {
    "users",
    "cases",
    "documents",
    "pages",
    "lines",
    "extraction_runs",
    "fields",
    "jobs",
    "audit_events",
    "flags",
    # D4 (migration 0005).
    "config_versions",
    "analysis_runs",
    "calculations",
    "income_components",
    "completeness_results",
    # D5 (migration 0006).
    "hardship_profiles",
    # D6 (migration 0007).
    "loan_scenarios",
    "loan_records",
    "transactions",
    "obligations",
    "budget_lines",
    # D6 (migration 0008).
    "reports",
    "findings",
    "review_conditions",
    "sign_offs",
    "agent_runs",
    "waterfall_results",
    "lender_views",
    # D7 (migration 0009).
    "credit_scores",
    "tradelines",
    "credit_inquiries",
    # Common layer (migration 0017): parties.
    "tenants",
    "parties",
    "party_identifiers",
    "party_addresses",
    # Common layer (migration 0018): loans and links.
    "loans",
    "loan_parties",
    "loan_source_links",
    "loan_financial_snapshots",
    "case_loans",
    "case_participants",
    # C4 (migration 0023): the relational form of analysis_runs.config_versions.
    "analysis_run_config_versions",
    # C3 (migration 0022): the relational form of lender_views.calculation_ids.
    "lender_view_calculations",
    # Common layer (migration 0019): document links, sync events and reconciliation.
    "document_source_links",
    "integration_events",
    "reconciliation_results",
    # Agent graph (migration 0033): the tool-call log and the graph's checkpoints.
    "agent_tool_calls",
    "agent_checkpoints",
    "agent_checkpoint_writes",
    # Guideline search (migration 0034).
    "rag_chunks",
    # Loss mitigation pipeline (migration 0035).
    "case_stage_records",
    "report_annotations",
    # Case communications (migration 0036).
    "drafts",
    "draft_versions",
    "draft_actions",
    # Case events (migration 0037).
    "case_events",
    # Compliance clock (migration 0038).
    "timing_items",
    "timing_actions",
    # Lending copilot (migration 0042): the portal, personal loans, hardship matching, chat.
    "applications",
    "application_versions",
    "application_consents",
    "information_requests",
    "borrower_messages",
    "case_status_history",
    "verification_checks",
    "policy_evaluations",
    "policy_exceptions",
    "loan_term_proposals",
    "application_outcomes",
    "servicing_accounts",
    "loan_match_requests",
    "chat_conversations",
    "chat_messages",
    "chat_tool_calls",
    # Review notes (migration 0043).
    "file_notes",
    # Policy lab (migration 0045).
    "policy_versions",
    "policy_datasets",
    "policy_dataset_rows",
    "policy_backtests",
    "policy_proposals",
    "policy_documents",
    "policy_ai_runs",
}
# Tables in the ``sap`` schema (the replicated SAP FS-CML data). Each SAP migration adds its group.
SAP_TABLES: set[str] = {
    # migration 0011: business partner
    "but000",
    "but020",
    "adrc",
    "but100",
    "but0bk",
    "bp001",
    "bp1010",
    # migration 0012: loan core
    "vdarl",
    "vdgpo",
    "vdzv",
    # migration 0013: conditions
    "vzzkoko",
    "vzzkopo",
    "vzzkopa",
    # migration 0014: flows
    "vdbobepp",
    "vdbepp",
    "vdbeki",
    "vdbepi",
    "vdausz",
    # migration 0015: customizing
    "tzpa",
    "tzpab",
    "tzc37",
    "tzb0a",
    # migration 0016: finance
    "t001",
    "ska1",
    "skb1",
    "t012",
    "t012k",
    "bkpf",
    "bseg",
    "acdoca",
}
# loan_scenarios is keyed by its case, as docs/database-schema.md says, so it has no `id` column.
NO_ID_COLUMN = {"loan_scenarios", "lender_view_calculations", "analysis_run_config_versions"}
SEQUENCES = {"case_ref_lp_seq", "case_ref_lm_seq", "case_ref_pl_seq"}


async def test_only_the_expected_tables_exist(conn: AsyncConnection) -> None:
    # Later tables (assets, credit, agents ...) arrive in their own migrations.
    result = await conn.execute(
        sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    )
    assert {row[0] for row in result} == D1_TABLES | {"alembic_version"}


async def test_sap_schema_exists_and_holds_only_the_sap_tables(conn: AsyncConnection) -> None:
    schema = await conn.execute(
        sa.text("SELECT 1 FROM information_schema.schemata WHERE schema_name = 'sap'")
    )
    assert schema.first() is not None
    result = await conn.execute(sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'sap'"))
    assert {row[0] for row in result} == SAP_TABLES


async def test_every_check_constraint_is_named_after_its_table(conn: AsyncConnection) -> None:
    """The naming convention reaches the migrations: an enum's CHECK is ``ck_<table>_<name>``.

    Alembic reads the convention from ``target_metadata``; if it cannot, the CHECK of every
    ``sa.Enum`` silently loses its prefix (``priority`` instead of ``ck_conditions_priority``).
    """
    rows = await conn.execute(
        sa.text(
            "SELECT c.relname AS table_name, k.conname FROM pg_constraint k "
            "JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE k.contype = 'c' AND n.nspname = 'public'"
        )
    )
    wrong = [
        f"{r.table_name}.{r.conname}"
        for r in rows
        if not r.conname.startswith(f"ck_{r.table_name}_")
    ]
    assert wrong == []


async def test_extensions_installed(conn: AsyncConnection) -> None:
    result = await conn.execute(sa.text("SELECT extname FROM pg_extension"))
    assert {"vector", "pg_trgm"} <= {row[0] for row in result}


async def test_every_row_has_a_uuid_key_and_a_timestamp(conn: AsyncConnection) -> None:
    """The schema doc's conventions: UUID primary keys, created_at (timestamptz) on every row."""
    rows = await conn.execute(
        sa.text(
            "SELECT table_name, column_name, data_type, column_default, is_nullable "
            "FROM information_schema.columns WHERE table_schema = 'public'"
        )
    )
    columns = {(r.table_name, r.column_name): r for r in rows}
    for table in D1_TABLES - {"audit_events"}:
        if table not in NO_ID_COLUMN:
            key = columns[(table, "id")]
            assert key.data_type == "uuid", table
            assert key.column_default == "gen_random_uuid()", table
        created = columns[(table, "created_at")]
        assert (created.data_type, created.is_nullable) == ("timestamp with time zone", "NO"), table
    # audit_events keeps a bigint identity key (orders events within one transaction) and `at`.
    assert columns[("audit_events", "id")].data_type == "bigint"
    at = columns[("audit_events", "at")]
    assert (at.data_type, at.is_nullable) == ("timestamp with time zone", "NO")


async def test_the_case_ref_sequences_exist(conn: AsyncConnection) -> None:
    rows = await conn.execute(sa.text("SELECT sequencename FROM pg_sequences"))
    assert {row[0] for row in rows} >= SEQUENCES


def test_models_match_migration(migrated_db_url: str) -> None:
    # Raises AutogenerateDiffsDetected if the models and the migration disagree.
    command.check(alembic_config(migrated_db_url))


async def _objects(url: str) -> tuple[set[str], set[str], set[str], set[str], set[str]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            tables = await connection.execute(
                sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            functions = await connection.execute(
                sa.text("SELECT proname FROM pg_proc WHERE proname = 'audit_events_block_mutation'")
            )
            sequences = await connection.execute(sa.text("SELECT sequencename FROM pg_sequences"))
            sap_tables = await connection.execute(
                sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'sap'")
            )
            schemas = await connection.execute(
                sa.text("SELECT schema_name FROM information_schema.schemata")
            )
            return (
                {r[0] for r in tables},
                {r[0] for r in functions},
                {r[0] for r in sequences},
                {r[0] for r in sap_tables},
                {r[0] for r in schemas},
            )
    finally:
        await engine.dispose()


def test_downgrade_removes_everything_and_upgrade_repeats(fresh_db_url: str) -> None:
    config = alembic_config(fresh_db_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    tables, functions, sequences, sap_tables, schemas = asyncio.run(_objects(fresh_db_url))
    assert tables == {"alembic_version"}
    assert functions == set()
    assert not SEQUENCES & sequences
    assert sap_tables == set()
    assert "sap" not in schemas

    command.upgrade(config, "head")
    tables, functions, sequences, sap_tables, schemas = asyncio.run(_objects(fresh_db_url))
    assert tables >= D1_TABLES
    assert functions == {"audit_events_block_mutation"}
    assert sequences >= SEQUENCES
    assert sap_tables == SAP_TABLES
    assert "sap" in schemas
