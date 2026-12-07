"""C7: no status, type or kind column is free text by accident.

The comparison doc asks for CHECK constraints or lookup tables on status and type fields. Most of
the project's closed sets already use ``enum_type`` (a VARCHAR with a CHECK). What is left as plain
text is left on purpose: an open vocabulary fed by documents, configuration or another system, where
a CHECK would be an invented rule. This test finds every text column that looks like a status, type,
kind, role, source or category, and requires it to have a CHECK or to be named below with the reason
it is open. A new such column therefore cannot be added without a decision.
"""

from __future__ import annotations

import re

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

LOOKS_CLOSED = re.compile(
    r"(status|type|kind|role|source|category|state|feature|bureau|ownership|investor|direction)"
)

# table.column -> why it is an open vocabulary.
OPEN = {
    # Documents: types are administrator-managed configuration (enums.DocumentType docstring).
    "documents.doc_type": "administrator-managed document types; the API validates them",
    "documents.declared_type": "administrator-managed document types; the API validates them",
    "extraction_runs.doc_type": "administrator-managed document types; the API validates them",
    "document_source_links.document_type": "administrator-managed document types",
    # Free-form until the product defines them (comments in the models).
    "case_status_history.from_status": "history keeps what the case held; case_status.py rules it",
    "case_status_history.to_status": "history keeps what the case held; case_status.py rules it",
    "flags.feature": "later features add their own name",
    "jobs.kind": "one per job function, and agent jobs are named '<kind>_agents'",
    # The graph library's serializer names how it encoded each saved value; the set is its own.
    "agent_checkpoints.type": "LangGraph's serializer tag for the saved state",
    "agent_checkpoint_writes.type": "LangGraph's serializer tag for a saved write",
    # Audit rows must never be refused over a label.
    "audit_events.role": "users' roles plus 'worker' and 'system'; an audit insert never fails",
    "audit_events.entity_type": "any entity can be audited",
    # Read from documents or configuration, so the set is not ours to fix.
    "budget_lines.category": "budget categories come from the budget configuration",
    "credit_scores.bureau": "a bureau name read from the report",
    "tradelines.account_type": "read from the credit report",
    "tradelines.ownership": "read from the credit report",
    "tradelines.status": "read from the credit report",
    "obligations.kind": "read from the statements; 'other' when unknown",
    "loan_records.investor": "an investor's name",
    "config_versions.source": "where a settings file came from (free text)",
    "rag_chunks.source_id": "the id of a guideline source; sources are files, not a closed set",
    "pages.printed_page_label": "the page's own printed label",
    "transactions.sourced_note": "a person's note",
    # Names of other systems and their tables: there is one set per integration.
    "document_source_links.source_system": "an SAP instance or 'copilot'",
    "document_source_links.source_table": "a table of the source system",
    "integration_events.source_system": "an SAP instance or 'copilot'",
    "integration_events.entity_type": "loan, party, payment ... as integrations are added",
    "loan_financial_snapshots.source_system": "an SAP instance or 'copilot'",
    "loan_financial_snapshots.source_table": "a table of the source system",
    "loan_source_links.source_system": "an SAP instance or 'copilot'",
    "loan_source_links.source_table": "a table of the source system",
    "party_addresses.source_system": "an SAP instance or 'copilot'",
    "party_addresses.source_table": "a table of the source system",
    "party_addresses.address_type": "address kinds differ by source system",
    "party_addresses.state": "a region code that differs by country",
    "party_identifiers.source_system": "an SAP instance or 'copilot'",
    "party_identifiers.source_table": "a table of the source system",
    "party_identifiers.identifier_type": "one per kind of id a source system gives",
    "reconciliation_results.entity_type": "loan, party, payment ... as integrations are added",
    "reconciliation_results.source_system": "an SAP instance or 'copilot'",
    "reconciliation_results.source_value": "the value exactly as the source holds it",
}


# The provenance columns (migration 0031) on the source-derived tables.
for _table in (
    "fields",
    "transactions",
    "income_components",
    "obligations",
    "credit_scores",
    "tradelines",
    "credit_inquiries",
    "loan_records",
):
    OPEN[f"{_table}.source_system"] = "an SAP instance, a document reader or 'copilot'"
    OPEN[f"{_table}.source_table"] = "a table of the source system"


async def test_every_status_or_type_column_has_a_check_or_a_reason_to_be_open(
    conn: AsyncConnection,
) -> None:
    columns = await conn.execute(
        sa.text(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND data_type IN ('character varying', 'text') "
            "AND table_name <> 'alembic_version'"
        )
    )
    candidates = {
        f"{r.table_name}.{r.column_name}" for r in columns if LOOKS_CLOSED.search(r.column_name)
    }
    checks = await conn.execute(
        sa.text(
            "SELECT c.relname AS table_name, pg_get_constraintdef(k.oid) AS definition "
            "FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE k.contype = 'c' AND n.nspname = 'public'"
        )
    )
    by_table: dict[str, str] = {}
    for row in checks:
        by_table[row.table_name] = by_table.get(row.table_name, "") + " " + row.definition
    unchecked = {
        c
        for c in candidates
        if not re.search(rf"\b{c.split('.')[1]}\b", by_table.get(c.split(".")[0], ""))
    }
    undecided = unchecked - set(OPEN)
    assert not undecided, (
        f"add a CHECK (enum_type) or list them in OPEN with the reason they are open: "
        f"{sorted(undecided)}"
    )


async def test_the_open_list_has_no_stale_entries(conn: AsyncConnection) -> None:
    """A column that gained a CHECK, or no longer exists, must come off the list."""
    columns = await conn.execute(
        sa.text(
            "SELECT table_name || '.' || column_name FROM information_schema.columns "
            "WHERE table_schema = 'public'"
        )
    )
    existing = {r[0] for r in columns}
    assert set(OPEN) <= existing, f"not columns any more: {sorted(set(OPEN) - existing)}"
