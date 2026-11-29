"""The common layer's loan tables (migration 0018).

``loans`` is the canonical loan identity; SAP's ``vdarl`` and the copilot's ``loan_records``
connect to it through ``loan_source_links``. These tests are the doc's scenarios 1, 2, 4, 5 and 6:
the same SAP loan twice, the same loan number under two company codes, a borrower with several
loans, a loan with several cases, and a loan with several borrowers.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.db.conftest import expect_db_error, insert_case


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


async def _loan(conn: AsyncConnection, ref: str | None = "MTG0000000001") -> uuid.UUID:
    result = await conn.execute(
        sa.text("INSERT INTO loans (display_ref) VALUES (:r) RETURNING id"), {"r": ref}
    )
    return result.scalar_one()


async def _party(conn: AsyncConnection, name: str = "Alex Smith") -> uuid.UUID:
    result = await conn.execute(
        sa.text(
            "INSERT INTO parties (party_type, full_name) VALUES ('individual', :n) RETURNING id"
        ),
        {"n": name},
    )
    return result.scalar_one()


_SAP_LINK = (
    "INSERT INTO loan_source_links (loan_id, source_system, source_table, source_record_key, "
    "sap_client, company_code, sarchiv, sap_loan_number) "
    "VALUES (:l, 'sap-demo', 'VDARL', CAST(:k AS jsonb), :c, :b, :a, :n)"
)


def _sap_params(loan: uuid.UUID, company: str = "1000", number: str = "MTG0000000001") -> dict:
    key = {"mandt": "100", "bukrs": company, "sarchiv": "", "ranl": number}
    return {"l": loan, "k": json.dumps(key), "c": "100", "b": company, "a": "", "n": number}


async def test_the_tables_have_the_documented_columns(conn: AsyncConnection) -> None:
    expected = {
        "loans": "id display_ref created_at updated_at",
        "loan_parties": (
            "id loan_id party_id relationship_type is_primary effective_from effective_to "
            "created_at"
        ),
        "loan_source_links": (
            "id loan_id source_system source_table source_record_key sap_client company_code "
            "sarchiv sap_loan_number created_at"
        ),
        "loan_financial_snapshots": (
            "id loan_id financial_type amount currency_code as_of_date source_system source_table "
            "source_record_key verification_status created_at"
        ),
        "case_loans": "id case_id loan_id relationship_type effective_from effective_to created_at",
        "case_participants": (
            "id case_id party_id participant_role is_primary position created_at"
        ),
    }
    for table, columns in expected.items():
        assert await _columns(conn, table) == set(columns.split()), table


# --- loan_source_links: scenarios 1 and 2 --------------------------------------------------


async def test_the_same_sap_loan_cannot_be_linked_twice(conn: AsyncConnection) -> None:
    """Doc scenario 1: importing the same SAP loan again must not add a second mapping."""
    loan = await _loan(conn)
    await conn.execute(sa.text(_SAP_LINK), _sap_params(loan))
    other = await _loan(conn, "other")
    await expect_db_error(conn, _SAP_LINK, **_sap_params(other))  # even for another canonical loan


async def test_the_same_loan_number_under_two_company_codes_stays_distinguishable(
    conn: AsyncConnection,
) -> None:
    """Doc scenario 2: MTG0000000001 in company 1000 and in company 2000 are two loans."""
    first, second = await _loan(conn), await _loan(conn)
    await conn.execute(sa.text(_SAP_LINK), _sap_params(first, company="1000"))
    await conn.execute(sa.text(_SAP_LINK), _sap_params(second, company="2000"))
    rows = await conn.execute(
        sa.text("SELECT company_code, loan_id FROM loan_source_links ORDER BY company_code")
    )
    assert [tuple(r) for r in rows] == [("1000", first), ("2000", second)]


async def test_an_sap_key_is_kept_whole_or_not_at_all(conn: AsyncConnection) -> None:
    loan = await _loan(conn)
    broken = _sap_params(loan) | {"a": None}  # no archiving indicator: part of the key is missing
    await expect_db_error(conn, _SAP_LINK, **broken)
    # An empty archiving indicator is a real value (live loans have a blank one): allowed.
    await conn.execute(sa.text(_SAP_LINK), _sap_params(loan))


async def test_a_non_sap_record_links_without_the_sap_columns_and_only_once(
    conn: AsyncConnection,
) -> None:
    loan = await _loan(conn)
    insert = (
        "INSERT INTO loan_source_links (loan_id, source_system, source_table, source_record_key) "
        "VALUES (:l, 'copilot', 'loan_records', CAST(:k AS jsonb))"
    )
    params = {"l": loan, "k": json.dumps({"id": str(uuid.uuid4())})}
    await conn.execute(sa.text(insert), params)
    await expect_db_error(conn, insert, **params)  # one link per source record
    await conn.execute(sa.text(insert), {"l": loan, "k": json.dumps({"id": "another"})})
    await expect_db_error(
        conn,
        "INSERT INTO loan_source_links (loan_id, source_system, source_table, source_record_key) "
        "VALUES (:l, 'copilot', 'loan_records', CAST('[1]' AS jsonb))",
        l=loan,
    )


# --- loan_parties: scenarios 4 and 6 -----------------------------------------------------------


async def test_a_borrower_can_have_several_loans_and_a_loan_several_parties(
    conn: AsyncConnection,
) -> None:
    alex, jordan = await _party(conn), await _party(conn, "Jordan Smith")
    first, second = await _loan(conn), await _loan(conn, "second")
    insert = (
        "INSERT INTO loan_parties (loan_id, party_id, relationship_type, is_primary) "
        "VALUES (:l, :p, :t, :m)"
    )
    for loan, party, kind, primary in (
        (first, alex, "borrower", True),
        (first, jordan, "co_borrower", False),
        (second, alex, "borrower", True),
    ):
        await conn.execute(sa.text(insert), {"l": loan, "p": party, "t": kind, "m": primary})
    count = (await conn.execute(sa.text("SELECT count(*) FROM loan_parties"))).scalar_one()
    assert count == 3
    await expect_db_error(conn, insert, l=first, p=alex, t="landlord", m=False)  # not a known role


async def test_a_loan_party_is_not_duplicated_even_without_a_start_date(
    conn: AsyncConnection,
) -> None:
    alex, loan = await _party(conn), await _loan(conn)
    insert = (
        "INSERT INTO loan_parties (loan_id, party_id, relationship_type) "
        "VALUES (:l, :p, 'borrower')"
    )
    await conn.execute(sa.text(insert), {"l": loan, "p": alex})
    await expect_db_error(conn, insert, l=loan, p=alex)  # NULL dates still count as equal


async def test_a_loan_has_at_most_one_current_primary_party(conn: AsyncConnection) -> None:
    alex, jordan, loan = await _party(conn), await _party(conn, "Jordan"), await _loan(conn)
    insert = (
        "INSERT INTO loan_parties (loan_id, party_id, relationship_type, is_primary, effective_to) "
        "VALUES (:l, :p, 'borrower', true, :t)"
    )
    await conn.execute(sa.text(insert), {"l": loan, "p": alex, "t": None})
    await expect_db_error(conn, insert, l=loan, p=jordan, t=None)
    # A past primary (it has ended) does not block a new one.
    await conn.execute(sa.text(insert), {"l": loan, "p": jordan, "t": date(2026, 1, 1)})


async def test_loan_dates_run_forwards_and_a_loan_with_parties_is_never_deleted(
    conn: AsyncConnection,
) -> None:
    alex, loan = await _party(conn), await _loan(conn)
    await expect_db_error(
        conn,
        "INSERT INTO loan_parties (loan_id, party_id, relationship_type, effective_from, "
        "effective_to) VALUES (:l, :p, 'borrower', :f, :t)",
        l=loan,
        p=alex,
        f=date(2026, 6, 1),
        t=date(2026, 1, 1),
    )
    await conn.execute(
        sa.text(
            "INSERT INTO loan_parties (loan_id, party_id, relationship_type) "
            "VALUES (:l, :p, 'borrower')"
        ),
        {"l": loan, "p": alex},
    )
    await expect_db_error(conn, "DELETE FROM loans WHERE id = :l", l=loan)
    await expect_db_error(conn, "DELETE FROM parties WHERE id = :p", p=alex)


# --- loan_financial_snapshots ------------------------------------------------------------------

_SNAPSHOT = (
    "INSERT INTO loan_financial_snapshots (loan_id, financial_type, amount, currency_code, "
    "as_of_date, source_system, source_table) VALUES (:l, :t, :a, :c, :d, 'sap-demo', 'VDARL')"
)


async def test_a_snapshot_has_one_meaning_a_currency_a_date_and_pending_verification(
    conn: AsyncConnection,
) -> None:
    loan = await _loan(conn)
    params = {"l": loan, "t": "original_amount", "a": Decimal("300000.00"), "c": "USD"}
    await conn.execute(sa.text(_SNAPSHOT), {**params, "d": date(2026, 11, 1)})
    row = (
        await conn.execute(
            sa.text("SELECT amount, verification_status FROM loan_financial_snapshots")
        )
    ).one()
    assert (row.amount, row.verification_status) == (Decimal("300000.00"), "pending")
    await expect_db_error(
        conn, _SNAPSHOT, **params, d=date(2026, 11, 1)
    )  # one figure per source and date
    await conn.execute(
        sa.text(_SNAPSHOT), {**params, "d": date(2026, 12, 1)}
    )  # another date is fine
    for bad in ({"c": "usd"}, {"c": "US"}, {"t": "amount"}):  # a bare "amount" has no meaning
        await expect_db_error(conn, _SNAPSHOT, **{**params, **bad, "d": date(2027, 1, 1)})


# --- case_loans and case_participants: scenarios 4, 5 and 6 ------------------------------------


async def test_one_loan_can_have_several_cases_and_a_case_several_loans(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    """Doc scenario 5: a loan has several cases over time; a case may reference several loans."""
    loan, related = await _loan(conn), await _loan(conn, "related")
    case_a = await insert_case(conn, user_id)
    case_b = await insert_case(conn, user_id, pillar="loss_mitigation")
    insert = "INSERT INTO case_loans (case_id, loan_id, relationship_type) VALUES (:c, :l, :t)"
    await conn.execute(sa.text(insert), {"c": case_a, "l": loan, "t": "primary"})
    await conn.execute(
        sa.text(insert), {"c": case_b, "l": loan, "t": "primary"}
    )  # same loan, 2nd case
    await conn.execute(sa.text(insert), {"c": case_a, "l": related, "t": "related"})
    await expect_db_error(conn, insert, c=case_a, l=loan, t="primary")  # not twice
    third = await _loan(conn, "third")
    await expect_db_error(conn, insert, c=case_a, l=third, t="primary")  # one primary loan per case


async def test_a_case_takes_its_links_with_it_but_a_linked_loan_is_protected(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    loan, case = await _loan(conn), await insert_case(conn, user_id)
    await conn.execute(
        sa.text("INSERT INTO case_loans (case_id, loan_id) VALUES (:c, :l)"), {"c": case, "l": loan}
    )
    await expect_db_error(conn, "DELETE FROM loans WHERE id = :l", l=loan)
    await conn.execute(sa.text("DELETE FROM cases WHERE id = :c"), {"c": case})
    left = (await conn.execute(sa.text("SELECT count(*) FROM case_loans"))).scalar_one()
    assert left == 0


async def test_case_participants_keep_their_order_and_have_one_primary(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    case = await insert_case(conn, user_id)
    alex, jordan = await _party(conn), await _party(conn, "Jordan Smith")
    insert = (
        "INSERT INTO case_participants (case_id, party_id, participant_role, is_primary, position) "
        "VALUES (:c, :p, :r, :m, :n)"
    )
    await conn.execute(sa.text(insert), {"c": case, "p": alex, "r": "borrower", "m": True, "n": 0})
    await expect_db_error(conn, insert, c=case, p=alex, r="borrower", m=False, n=1)  # twice
    await expect_db_error(
        conn, insert, c=case, p=jordan, r="co_borrower", m=True, n=1
    )  # 2nd primary
    await expect_db_error(
        conn, insert, c=case, p=jordan, r="co_borrower", m=False, n=0
    )  # same slot
    await expect_db_error(conn, insert, c=case, p=jordan, r="co_borrower", m=False, n=-1)
    await expect_db_error(conn, insert, c=case, p=jordan, r="landlord", m=False, n=1)
    await conn.execute(
        sa.text(insert), {"c": case, "p": jordan, "r": "co_borrower", "m": False, "n": 1}
    )
