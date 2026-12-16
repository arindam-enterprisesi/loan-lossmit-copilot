"""The link from the copied SAP rows to the common layer (B4, link step), on the real schema.

Rows are put into schema ``sap`` by hand (the loader's own tests cover the copy). Covered: a loan
and its people become canonical records with the SAP key kept whole; a rerun does nothing; what
exists is never overwritten; new rows are added alone; a loan's partners are found through its
contract number; partners SAP marks deleted, or that are missing, are not linked; the same contract
number under two company codes stays two loans; snapshots hold only SAP's own figures and change
only when SAP's value does; nothing is written to schema ``sap``; and no name reaches a log line or
an event.
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ProcessingStatus
from app.services.sap_sync.mapper import map_sap_to_common

TODAY = date(2026, 11, 30)
NAME = "Zebulon Quillfeather"


async def _sap(session: AsyncSession, table: str, **values: Any) -> None:
    values.setdefault("source_hash", f"h-{table}-{len(values)}-{sorted(values.items())!s:.40}")
    columns = ", ".join(values)
    marks = ", ".join(f":{k}" for k in values)
    await session.execute(sa.text(f"INSERT INTO sap.{table} ({columns}) VALUES ({marks})"), values)


async def _partner(
    session: AsyncSession, partner: str = "1000000123", *, last: str = "Quillfeather", **extra: Any
) -> None:
    await _sap(
        session,
        "but000",
        client="100",
        partner=partner,
        type="1",
        name_first="Zebulon",
        name_last=last,
        birthdt=date(1985, 3, 14),
        xdele=extra.pop("xdele", ""),
        **extra,
    )
    address = f"5{partner[-5:]}"  # one address number per partner
    await _sap(session, "but020", client="100", partner=partner, addrnumber=address, xdfadr="X")
    await _sap(
        session,
        "adrc",
        client="100",
        addrnumber=address,
        date_from=date(2026, 1, 1),
        nation="",
        street="Example Street",
        house_num1="100",
        city1="Austin",
        region="TX",
        post_code1="78701",
        country="US",
    )


async def _loan(
    session: AsyncSession,
    ranl: str = "MTG0000000001",
    *,
    bukrs: str = "1000",
    borrower: str = "1000000123",
    commitment: str = "300000.00",
) -> None:
    await _sap(
        session,
        "vdarl",
        mandt="100",
        bukrs=bukrs,
        sarchiv="",
        ranl=ranl,
        rdarnehm=borrower,
        santwhr="USD",
        bzusage=Decimal(commitment),
    )
    await _sap(
        session,
        "vzzkoko",
        mandt="100",
        bukrs=bukrs,
        sanlf="300",
        rkey1=ranl,
        dguel_kk=date(2026, 11, 1),
        nlfd_ang="001",
        orig_credit_sum=Decimal("300000.00"),
        curr_credit_sum=Decimal("300000.00"),
        bzahlung=Decimal("1896.20"),
    )


async def _partner_row(
    session: AsyncSession,
    ranl: str,
    partner: str,
    role: str,
    *,
    start: date | None = date(2026, 11, 1),
    end: date | None = date(9999, 12, 31),
) -> None:
    await _sap(
        session,
        "vdgpo",
        mandt="100",
        snumobj="01",
        sobjekt=ranl,
        partnr=partner,
        roletyp=role,
        dtrans=date(2026, 10, 12),
        dbebez=start,
        denbez=end,
    )


async def _one(session: AsyncSession, sql: str, **params: Any) -> Any:
    return (await session.execute(sa.text(sql), params)).scalar_one()


async def _rows(session: AsyncSession, sql: str, **params: Any) -> list[Any]:
    return list((await session.execute(sa.text(sql), params)).all())


async def test_a_loan_and_its_borrower_become_canonical_records_with_the_sap_key_kept(
    session: AsyncSession,
) -> None:
    await _partner(session)
    await _loan(session)
    await _partner_row(session, "MTG0000000001", "1000000123", "BORROW")
    result = await map_sap_to_common(session, today=TODAY)
    assert (result.status, result.parties, result.addresses, result.loans) == ("mapped", 1, 1, 1)
    assert (result.loan_parties, result.snapshots, result.skipped) == (1, 4, 0)

    party = (await _rows(session, "SELECT * FROM parties"))[0]._mapping
    assert (party["party_type"], party["full_name"]) == ("individual", NAME)
    assert party["date_of_birth"] == date(1985, 3, 14)
    ident = (await _rows(session, "SELECT * FROM party_identifiers"))[0]._mapping
    assert (ident["source_system"], ident["identifier_type"]) == ("sap-replica", "sap_partner")
    assert (ident["scope"], ident["identifier_value"]) == (
        "100",
        "1000000123",
    )  # the client scopes it
    address = (await _rows(session, "SELECT * FROM party_addresses"))[0]._mapping
    assert (address["address_line_1"], address["city"], address["state"]) == (
        "Example Street 100",
        "Austin",
        "TX",
    )
    assert (address["country_code"], address["address_type"]) == ("US", "standard")

    link = (await _rows(session, "SELECT * FROM loan_source_links"))[0]._mapping
    assert (link["sap_client"], link["company_code"], link["sarchiv"]) == ("100", "1000", "")
    assert link["sap_loan_number"] == "MTG0000000001"  # all four key parts, sarchiv included
    assert link["source_record_key"] == {
        "mandt": "100",
        "bukrs": "1000",
        "sarchiv": "",
        "ranl": "MTG0000000001",
    }
    loan_party = (await _rows(session, "SELECT * FROM loan_parties"))[0]._mapping
    assert (loan_party["relationship_type"], loan_party["is_primary"]) == ("borrower", True)
    assert loan_party["effective_from"] == date(2026, 11, 1)
    assert loan_party["effective_to"] is None  # SAP's 9999-12-31 means "no end"


async def test_the_snapshots_hold_only_figures_sap_stores_itself(session: AsyncSession) -> None:
    await _partner(session)
    await _loan(session)
    await map_sap_to_common(session, today=TODAY)
    rows = await _rows(
        session,
        "SELECT financial_type, amount, currency_code, as_of_date, source_table "
        "FROM loan_financial_snapshots ORDER BY financial_type",
    )
    assert [tuple(r) for r in rows] == [
        ("commitment_amount", Decimal("300000.00"), "USD", TODAY, "VDARL"),
        ("current_loan_amount", Decimal("300000.00"), "USD", TODAY, "VZZKOKO"),
        ("original_amount", Decimal("300000.00"), "USD", TODAY, "VZZKOKO"),
        ("scheduled_payment", Decimal("1896.20"), "USD", TODAY, "VZZKOKO"),
    ]  # no outstanding principal or arrears: those are derived, not stored in SAP


async def test_a_rerun_changes_nothing_and_is_reported_as_unchanged(session: AsyncSession) -> None:
    await _partner(session)
    await _loan(session)
    await map_sap_to_common(session, today=TODAY)
    before = await _one(session, "SELECT count(*) FROM integration_events")
    again = await map_sap_to_common(session, today=TODAY)
    assert again.status == "unchanged"
    assert await _one(session, "SELECT count(*) FROM integration_events") == before


async def test_new_sap_rows_add_only_their_own_records(session: AsyncSession) -> None:
    await _partner(session)
    await _loan(session)
    await _partner_row(session, "MTG0000000001", "1000000123", "BORROW")
    await map_sap_to_common(session, today=TODAY)

    await _partner(session, "1000000124", last="Other")  # a second person
    await _loan(session, "MTG0000000002", borrower="1000000124")
    await _partner_row(session, "MTG0000000002", "1000000124", "BORROW")
    result = await map_sap_to_common(session, today=TODAY)
    assert (result.parties, result.loans, result.loan_parties) == (1, 1, 1)
    assert await _one(session, "SELECT count(*) FROM loans") == 2
    assert await _one(session, "SELECT count(*) FROM party_identifiers") == 2


async def test_what_already_exists_is_never_overwritten(session: AsyncSession) -> None:
    await _partner(session)
    await _loan(session)
    await map_sap_to_common(session, today=TODAY)
    # A person corrected the name in the copilot; SAP's copy then changes too.
    await session.execute(sa.text("UPDATE parties SET full_name = 'Corrected By A Person'"))
    await session.execute(
        sa.text("UPDATE sap.but000 SET name_last = 'Changed', source_hash = 'new'")
    )
    result = await map_sap_to_common(session, today=TODAY)
    assert result.status == "mapped" and result.parties == 0  # it looked, and found nothing to add
    assert await _one(session, "SELECT full_name FROM parties") == "Corrected By A Person"


async def test_roles_dates_and_the_main_borrower_follow_sap(session: AsyncSession) -> None:
    await _partner(session, "1000000123")
    await _partner(session, "1000000124", last="Second")
    await _partner(session, "1000000900", last="Escrow")
    await _loan(session)
    await _partner_row(session, "MTG0000000001", "1000000123", "BORROW")
    await _partner_row(session, "MTG0000000001", "1000000124", "COBORR", end=date(2030, 1, 1))
    await _partner_row(session, "MTG0000000001", "1000000900", "PAYEE")
    await map_sap_to_common(session, today=TODAY)
    rows = await _rows(
        session,
        "SELECT p.last_name, lp.relationship_type, lp.is_primary, lp.effective_to "
        "FROM loan_parties lp JOIN parties p ON p.id = lp.party_id ORDER BY p.last_name",
    )
    assert [tuple(r) for r in rows] == [
        ("Escrow", "payee", False, None),
        ("Quillfeather", "borrower", True, None),  # the loan's main borrower is the primary
        ("Second", "co_borrower", False, date(2030, 1, 1)),  # an end date is kept
    ]


async def test_the_main_borrower_is_on_the_loan_even_if_no_partner_row_lists_them(
    session: AsyncSession,
) -> None:
    await _partner(session)
    await _loan(session)  # no vdgpo row at all
    result = await map_sap_to_common(session, today=TODAY)
    assert result.loan_parties == 1
    assert await _one(session, "SELECT is_primary FROM loan_parties") is True


async def test_partners_sap_marks_deleted_or_that_are_missing_are_not_linked(
    session: AsyncSession,
) -> None:
    await _partner(session, "1000000123")
    await _partner(session, "1000000555", last="Gone", xdele="X")  # central deletion flag
    await _loan(session)
    await _partner_row(session, "MTG0000000001", "1000000123", "BORROW")
    await _partner_row(session, "MTG0000000001", "1000000555", "COBORR")  # deleted partner
    await _partner_row(session, "MTG0000000001", "1000000777", "COBORR")  # not in but000 at all
    result = await map_sap_to_common(session, today=TODAY)
    assert (result.parties, result.loan_parties, result.skipped) == (1, 1, 2)


async def test_the_same_contract_number_under_two_company_codes_stays_two_loans(
    session: AsyncSession,
) -> None:
    await _partner(session)
    await _loan(session, "MTG0000000001", bukrs="1000")
    await _loan(session, "MTG0000000001", bukrs="2000")
    await _partner_row(
        session, "MTG0000000001", "1000000123", "BORROW"
    )  # no company code: ambiguous
    result = await map_sap_to_common(session, today=TODAY)
    assert result.loans == 2 and result.skipped == 1
    codes = await _rows(session, "SELECT company_code FROM loan_source_links ORDER BY 1")
    assert [r[0] for r in codes] == ["1000", "2000"]
    assert await _one(session, "SELECT count(*) FROM loan_parties") == 0  # never guess which loan


async def test_a_snapshot_is_added_only_when_sap_s_value_changes_and_once_a_day(
    session: AsyncSession,
) -> None:
    await _partner(session)
    await _loan(session)
    await map_sap_to_common(session, today=TODAY)
    # A new day, but SAP says the same: nothing new.
    await session.execute(sa.text("UPDATE sap.vdarl SET source_hash = 'touched'"))
    assert (await map_sap_to_common(session, today=date(2026, 12, 1))).snapshots == 0
    # SAP's commitment changes: a new snapshot, and the old one stays.
    await session.execute(
        sa.text("UPDATE sap.vdarl SET bzusage = 310000.00, source_hash = 'changed'")
    )
    result = await map_sap_to_common(session, today=date(2026, 12, 2))
    assert result.snapshots == 1
    amounts = await _rows(
        session,
        "SELECT amount, as_of_date FROM loan_financial_snapshots "
        "WHERE financial_type = 'commitment_amount' ORDER BY as_of_date",
    )
    assert [tuple(r) for r in amounts] == [
        (Decimal("300000.00"), TODAY),
        (Decimal("310000.00"), date(2026, 12, 2)),
    ]
    # Changed again the same day: one figure per day, so it waits for the next run.
    await session.execute(
        sa.text("UPDATE sap.vdarl SET bzusage = 320000.00, source_hash = 'again'")
    )
    assert (await map_sap_to_common(session, today=date(2026, 12, 2))).snapshots == 0


async def test_amounts_are_rounded_to_the_cent_not_truncated(session: AsyncSession) -> None:
    await _partner(session)
    await _loan(session, commitment="300000.005")
    await map_sap_to_common(session, today=TODAY)
    amount = await _one(
        session,
        "SELECT amount FROM loan_financial_snapshots WHERE financial_type = 'commitment_amount'",
    )
    assert amount == Decimal("300000.01")


async def test_nothing_is_written_to_schema_sap(session: AsyncSession) -> None:
    await _partner(session)
    await _loan(session)
    await _partner_row(session, "MTG0000000001", "1000000123", "BORROW")
    tables = ("but000", "but020", "adrc", "vdarl", "vdgpo", "vzzkoko")
    snapshot = {
        t: await _rows(
            session, f"SELECT md5(string_agg(x::text, '|' ORDER BY x::text)) FROM sap.{t} x"
        )
        for t in tables
    }
    await map_sap_to_common(session, today=TODAY)
    for t in tables:
        assert (
            await _rows(
                session, f"SELECT md5(string_agg(x::text, '|' ORDER BY x::text)) FROM sap.{t} x"
            )
            == snapshot[t]
        )


async def test_the_event_and_the_log_hold_counts_never_names(
    session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    await _partner(session)
    await _loan(session)
    with caplog.at_level(logging.INFO):
        await map_sap_to_common(session, today=TODAY)
    event = (
        await _rows(
            session,
            "SELECT processing_status, payload, event_id FROM integration_events "
            "WHERE entity_type = 'sap.common_layer'",
        )
    )[0]
    assert event.processing_status == ProcessingStatus.COMPLETED.value
    assert event.payload == {
        "parties": 1,
        "addresses": 1,
        "loans": 1,
        "loan_parties": 1,
        "snapshots": 4,
        "skipped": 0,
    }
    assert event.event_id.startswith("sap-replica:map:")
    everything = caplog.text + str(event)
    assert "Zebulon" not in everything and "Quillfeather" not in everything
    assert "Example Street" not in everything
