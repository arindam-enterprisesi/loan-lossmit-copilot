"""D1: recording and reviewing a difference between SAP and the copilot, on the real schema.

Doc scenario 7: an OCR or AI value that differs from SAP is recorded and both values stay. A
repeat with the same values stores nothing new; changed values start a new row and keep the old.
A person's review records who, when and why, and cannot rewrite a difference already reviewed.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import FinancialType, ReconciliationStatus, Role
from app.db.models import LoanFinancialSnapshot, ReconciliationResult
from app.services import reconciliation
from app.services.reconciliation import Figure, ReconciliationError
from app.services.security import CurrentUser

AS_OF = date(2026, 11, 29)


def _sap(value: str = "250000.00") -> Figure:
    return Figure("sap-demo", Decimal(value), "USD", AS_OF)


def _copilot(value: str = "248500.00") -> Figure:
    return Figure("copilot", Decimal(value), "USD", AS_OF)


async def _loan(session: AsyncSession) -> uuid.UUID:
    return (
        await session.execute(sa.text("INSERT INTO loans (display_ref) VALUES ('L') RETURNING id"))
    ).scalar_one()


async def _record(
    session: AsyncSession, loan: uuid.UUID, sap: Figure, other: Figure
) -> ReconciliationResult:
    return await reconciliation.record_comparison(
        session,
        loan_id=loan,
        case_id=None,
        entity_type="loan",
        field_name="outstanding_principal",
        sap=sap,
        other=other,
        evidence={"line_refs": ["p1-L31"]},
    )


def _user(user_id: uuid.UUID) -> CurrentUser:
    return CurrentUser(id=str(user_id), name="Test User", role=Role.UNDERWRITER)


async def _count(session: AsyncSession) -> int:
    return (
        await session.execute(sa.text("SELECT count(*) FROM reconciliation_results"))
    ).scalar_one()


async def test_a_difference_keeps_both_values_the_working_and_the_evidence(
    session: AsyncSession,
) -> None:
    loan = await _loan(session)
    result = await _record(session, loan, _sap(), _copilot())
    assert result.reconciliation_status is ReconciliationStatus.MISMATCH
    assert (result.source_value, result.comparison_value) == ("250000.00", "248500.00")
    assert (result.source_system, result.comparison_system) == ("sap-demo", "copilot")
    assert result.difference_details is not None
    assert result.difference_details["value"] == "1500.00"
    assert "outside tolerance" in result.difference_details["working"]
    assert result.evidence == {"line_refs": ["p1-L31"]}
    assert result.reviewed_by is None and result.reviewed_at is None


async def test_values_within_the_tolerance_are_recorded_as_matched(session: AsyncSession) -> None:
    result = await _record(session, await _loan(session), _sap(), _copilot("249000.00"))
    assert result.reconciliation_status is ReconciliationStatus.MATCHED


async def test_figures_that_cannot_be_compared_stay_pending_with_the_reason(
    session: AsyncSession,
) -> None:
    other = Figure("copilot", Decimal("248500.00"), "EUR", AS_OF)
    result = await _record(session, await _loan(session), _sap(), other)
    assert result.reconciliation_status is ReconciliationStatus.PENDING
    assert result.difference_details is not None
    assert "different currencies" in result.difference_details["not_comparable"]


async def test_the_same_comparison_again_is_not_stored_twice(session: AsyncSession) -> None:
    loan = await _loan(session)
    first = await _record(session, loan, _sap(), _copilot())
    again = await _record(session, loan, _sap(), _copilot())
    assert again.id == first.id
    assert await _count(session) == 1


async def test_changed_values_start_a_new_row_and_the_old_one_is_kept(
    session: AsyncSession,
) -> None:
    loan = await _loan(session)
    first = await _record(session, loan, _sap(), _copilot("248500.00"))
    second = await _record(session, loan, _sap(), _copilot("250000.00"))  # the copilot value moved
    assert second.id != first.id
    assert (first.comparison_value, first.reconciliation_status) == (
        "248500.00",
        ReconciliationStatus.MISMATCH,
    )
    assert second.reconciliation_status is ReconciliationStatus.MATCHED
    assert await _count(session) == 2


async def test_a_comparison_needs_a_loan_or_a_case(session: AsyncSession) -> None:
    with pytest.raises(ReconciliationError, match="a loan or a case"):
        await reconciliation.record_comparison(
            session,
            loan_id=None,
            case_id=None,
            entity_type="loan",
            field_name="x",
            sap=_sap(),
            other=_copilot(),
        )


async def test_a_snapshot_is_compared_with_the_value_the_copilot_holds(
    session: AsyncSession,
) -> None:
    loan = await _loan(session)
    snapshot = LoanFinancialSnapshot(
        loan_id=loan,
        financial_type=FinancialType.OUTSTANDING_PRINCIPAL,
        amount=Decimal("250000.00"),
        currency_code="USD",
        as_of_date=AS_OF,
        source_system="sap-demo",
        source_table="VDBEPI",
        source_record_key={"bukrs": "1000", "ranl": "MTG0000000001"},
    )
    session.add(snapshot)
    await session.flush()
    result = await reconciliation.compare_snapshot(
        session, snapshot, _copilot(), evidence={"line_refs": ["p1-L31"]}
    )
    assert (result.loan_id, result.field_name) == (loan, "outstanding_principal")
    assert result.reconciliation_status is ReconciliationStatus.MISMATCH
    assert result.evidence is not None
    assert result.evidence["source_table"] == "VDBEPI"  # where SAP's figure came from (rule 2)
    assert result.evidence["snapshot_id"] == str(snapshot.id)
    assert result.evidence["line_refs"] == ["p1-L31"]


# --- review ---------------------------------------------------------------------------------


async def test_a_review_records_who_when_and_why_and_keeps_both_values(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await _record(session, await _loan(session), _sap(), _copilot())
    await reconciliation.review(
        session,
        _user(user_id),
        result.id,
        status=ReconciliationStatus.RESOLVED,
        reason="Checked the statement date; SAP is current.",
    )
    assert result.reconciliation_status is ReconciliationStatus.RESOLVED
    assert result.reviewed_by == user_id and result.reviewed_at is not None
    assert result.review_reason == "Checked the statement date; SAP is current."
    # Nothing was overwritten.
    assert (result.source_value, result.comparison_value) == ("250000.00", "248500.00")
    event = (
        await session.execute(
            sa.text(
                "SELECT action, before, after, reason FROM audit_events "
                "WHERE entity_id = :i ORDER BY id DESC LIMIT 1"
            ),
            {"i": result.id},
        )
    ).one()
    assert event.action == "reconciliation.reviewed"
    assert event.before == {"reconciliation_status": "mismatch"}
    assert event.after == {"reconciliation_status": "resolved"}
    assert event.reason == "Checked the statement date; SAP is current."


async def test_resolving_or_rejecting_needs_a_reason_but_taking_a_look_does_not(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await _record(session, await _loan(session), _sap(), _copilot())
    for status in (ReconciliationStatus.RESOLVED, ReconciliationStatus.REJECTED):
        for reason in (None, "   "):
            with pytest.raises(ReconciliationError, match="needs a reason"):
                await reconciliation.review(
                    session, _user(user_id), result.id, status=status, reason=reason
                )
    await reconciliation.review(
        session, _user(user_id), result.id, status=ReconciliationStatus.UNDER_REVIEW, reason=None
    )
    assert result.reconciliation_status is ReconciliationStatus.UNDER_REVIEW


async def test_a_person_cannot_set_matched_or_mismatch(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await _record(session, await _loan(session), _sap(), _copilot())
    for status in (ReconciliationStatus.MATCHED, ReconciliationStatus.MISMATCH):
        with pytest.raises(ReconciliationError, match="not"):
            await reconciliation.review(
                session, _user(user_id), result.id, status=status, reason="because"
            )


async def test_a_reviewed_difference_cannot_be_rewritten(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    loan = await _loan(session)
    result = await _record(session, loan, _sap(), _copilot())
    await reconciliation.review(
        session, _user(user_id), result.id, status=ReconciliationStatus.REJECTED, reason="Not SAP's"
    )
    with pytest.raises(ReconciliationError, match="already rejected"):
        await reconciliation.review(
            session, _user(user_id), result.id, status=ReconciliationStatus.RESOLVED, reason="x"
        )
    # And a matched one needs no review at all.
    matched = await _record(session, loan, _sap(), _copilot("250000.00"))
    with pytest.raises(ReconciliationError, match="already matched"):
        await reconciliation.review(
            session,
            _user(user_id),
            matched.id,
            status=ReconciliationStatus.RESOLVED,
            reason="x",
        )


async def test_a_review_of_an_unknown_result_is_refused(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    with pytest.raises(ReconciliationError, match="no such"):
        await reconciliation.review(
            session,
            _user(user_id),
            uuid.uuid4(),
            status=ReconciliationStatus.UNDER_REVIEW,
            reason=None,
        )
