"""The common layer's integration tables (migration 0019).

Doc scenario 9 (the same integration event delivered twice) and scenario 7 (an AI value that
differs from SAP is recorded, never silently overwriting either side).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.db.conftest import expect_db_error


async def _columns(conn: AsyncConnection, table: str) -> set[str]:
    rows = await conn.execute(
        sa.text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t "
            "AND column_name <> 'tenant_id'"
        ),
        {"t": table},
    )
    return {r[0] for r in rows}


async def _loan(conn: AsyncConnection) -> uuid.UUID:
    result = await conn.execute(
        sa.text("INSERT INTO loans (display_ref) VALUES ('L') RETURNING id")
    )
    return result.scalar_one()


async def test_the_tables_have_the_documented_columns(conn: AsyncConnection) -> None:
    expected = {
        "document_source_links": (
            "id document_id source_system source_table source_record_key loan_id case_id "
            "document_type created_at"
        ),
        "integration_events": (
            "id source_system target_system entity_type source_record_key event_type event_id "
            "payload processing_status retry_count error created_at processed_at"
        ),
        "reconciliation_results": (
            "id loan_id case_id calculation_id entity_type field_name source_system source_value "
            "comparison_system comparison_value difference_details evidence reconciliation_status "
            "reviewed_by reviewed_at review_reason created_at"
        ),
    }
    for table, columns in expected.items():
        assert await _columns(conn, table) == set(columns.split()), table


# --- document_source_links ----------------------------------------------------------------------


async def test_a_document_links_to_an_sap_record_once_and_goes_with_its_document(
    conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    loan = await _loan(conn)
    insert = (
        "INSERT INTO document_source_links (document_id, source_system, source_table, "
        "source_record_key, loan_id, case_id, document_type) "
        "VALUES (:d, 'sap-demo', 'VDARL', CAST(:k AS jsonb), :l, :c, 'mortgage_statement')"
    )
    params = {
        "d": document_id,
        "k": json.dumps({"bukrs": "1000", "ranl": "MTG0000000001"}),
        "l": loan,
        "c": case_id,
    }
    await conn.execute(sa.text(insert), params)
    await expect_db_error(conn, insert, **params)  # the same link twice
    await expect_db_error(conn, insert, **{**params, "k": "[1]"})  # the key is a JSON object
    await conn.execute(sa.text("DELETE FROM documents WHERE id = :d"), {"d": document_id})
    left = (await conn.execute(sa.text("SELECT count(*) FROM document_source_links"))).scalar_one()
    assert left == 0


# --- integration_events: scenario 9 --------------------------------------------------------------

_EVENT = (
    "INSERT INTO integration_events (source_system, target_system, entity_type, event_type, "
    "event_id) VALUES ('sap-demo', 'copilot', 'loan', :t, :e)"
)


async def test_an_event_delivered_twice_is_stored_once(conn: AsyncConnection) -> None:
    """Doc scenario 9: the same event id again must not create a second event."""
    await conn.execute(sa.text(_EVENT), {"t": "insert", "e": "sap-demo:VDARL:1000:MTG1:v1"})
    await expect_db_error(conn, _EVENT, t="update", e="sap-demo:VDARL:1000:MTG1:v1")
    row = (
        await conn.execute(
            sa.text("SELECT processing_status, retry_count, processed_at FROM integration_events")
        )
    ).one()
    assert (row.processing_status, row.retry_count, row.processed_at) == ("pending", 0, None)


async def test_an_event_has_a_known_type_status_and_a_non_negative_retry_count(
    conn: AsyncConnection,
) -> None:
    await expect_db_error(conn, _EVENT, t="merge", e="e1")
    await expect_db_error(
        conn,
        "INSERT INTO integration_events (source_system, target_system, entity_type, event_type, "
        "event_id, processing_status) VALUES ('a', 'b', 'loan', 'insert', 'e2', 'done')",
    )
    await expect_db_error(
        conn,
        "INSERT INTO integration_events (source_system, target_system, entity_type, event_type, "
        "event_id, retry_count) VALUES ('a', 'b', 'loan', 'insert', 'e3', -1)",
    )


# --- reconciliation_results: scenario 7 ----------------------------------------------------------

_RECON = (
    "INSERT INTO reconciliation_results (loan_id, entity_type, field_name, source_system, "
    "source_value, comparison_system, comparison_value, difference_details, "
    "reconciliation_status, reviewed_by, reviewed_at, review_reason) "
    "VALUES (:l, 'loan', 'outstanding_principal', 'sap-demo', '250000.00', 'copilot', "
    "'248500.00', CAST(:d AS jsonb), :s, :u, :a, :r)"
)
REVIEWED_AT = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
_DIFF = json.dumps({"value": "1500.00", "working": "250000.00 - 248500.00 = 1500.00"})


async def test_a_difference_keeps_both_values_and_starts_pending(conn: AsyncConnection) -> None:
    """Doc scenario 7: the SAP value and the AI value both stay; nothing is overwritten."""
    loan = await _loan(conn)
    await conn.execute(
        sa.text(_RECON), {"l": loan, "d": _DIFF, "s": "mismatch", "u": None, "a": None, "r": None}
    )
    row = (
        await conn.execute(
            sa.text(
                "SELECT source_value, comparison_value, difference_details->>'value' AS diff, "
                "reconciliation_status FROM reconciliation_results"
            )
        )
    ).one()
    assert tuple(row) == ("250000.00", "248500.00", "1500.00", "mismatch")
    default = (
        await conn.execute(
            sa.text(
                "INSERT INTO reconciliation_results (loan_id, entity_type, field_name, "
                "source_system, comparison_system) VALUES (:l, 'loan', 'f', 'a', 'b') "
                "RETURNING reconciliation_status"
            ),
            {"l": loan},
        )
    ).scalar_one()
    assert default == "pending"


async def test_resolving_a_difference_records_who_when_and_why(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    loan = await _loan(conn)
    base = {"l": loan, "d": _DIFF}
    for status in ("resolved", "rejected"):
        # No reviewer, time or reason: refused. A sign-off records that a person looked.
        await expect_db_error(conn, _RECON, **base, s=status, u=None, a=None, r=None)
        await expect_db_error(conn, _RECON, **base, s=status, u=user_id, a=REVIEWED_AT, r="  ")
        await conn.execute(
            sa.text(_RECON),
            {**base, "s": status, "u": user_id, "a": REVIEWED_AT, "r": "Checked SAP"},
        )
    await expect_db_error(conn, _RECON, **base, s="approved", u=None, a=None, r=None)


async def test_a_difference_is_about_a_loan_or_a_case_and_json_columns_are_objects(
    conn: AsyncConnection,
) -> None:
    await expect_db_error(
        conn,
        "INSERT INTO reconciliation_results (entity_type, field_name, source_system, "
        "comparison_system) VALUES ('loan', 'f', 'a', 'b')",
    )
    loan = await _loan(conn)
    await expect_db_error(
        conn,
        "INSERT INTO reconciliation_results (loan_id, entity_type, field_name, source_system, "
        "comparison_system, evidence) VALUES (:l, 'loan', 'f', 'a', 'b', CAST('[1]' AS jsonb))",
        l=loan,
    )
