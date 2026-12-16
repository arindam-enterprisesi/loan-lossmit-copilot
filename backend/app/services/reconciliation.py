"""Compares an SAP value with a value the copilot read or calculated (the common layer, D1).

Two systems can hold different figures for the same thing: SAP says the outstanding balance is
250,000.00, a document the copilot read says 248,500.00. Neither is overwritten. The comparison is
done in code with ``Decimal`` (CLAUDE.md rule 1) and stored as ``{value, working}`` in
``reconciliation_results.difference_details``, beside both original values, the evidence each came
from (rule 2) and the settings version used (rule 4). A person's review records who looked, when and
why; it is not a decision about the borrower or the loan (rule 3).

The tolerance is the one the cross-document checks already use: the larger of an absolute amount and
a share of the larger figure (``tolerance_absolute`` and ``tolerance_relative`` in
``config/thresholds.yaml``, labelled illustrative). Values are only compared when they are in the
same currency and as of the same date; otherwise the result stays ``pending`` and says why.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ReconciliationStatus
from app.db.models import LoanFinancialSnapshot, ReconciliationResult
from app.services import audit
from app.services.analysis_config import ThresholdsConfig, get_analysis_config
from app.services.calculations import cents
from app.services.normalize import display_amount
from app.services.security import CurrentUser

# What a person may set. ``matched`` and ``mismatch`` are only ever worked out by the comparison.
REVIEW_STATUSES = {
    ReconciliationStatus.UNDER_REVIEW,
    ReconciliationStatus.RESOLVED,
    ReconciliationStatus.REJECTED,
}
OPEN_STATUSES = {
    ReconciliationStatus.PENDING,
    ReconciliationStatus.MISMATCH,
    ReconciliationStatus.UNDER_REVIEW,
}


class ReconciliationError(Exception):
    """A review that cannot be recorded (and why)."""


@dataclass(frozen=True)
class Figure:
    """One side of a comparison."""

    system: str
    value: Decimal
    currency: str
    as_of: date


@dataclass(frozen=True)
class Comparison:
    status: ReconciliationStatus
    working: str
    details: dict[str, Any]  # what is stored in ``difference_details``


def _exact(value: Decimal) -> str:
    return format(value, "f")


def compare(sap: Figure, other: Figure, thresholds: ThresholdsConfig) -> Comparison:
    """The difference between two figures, with its working. Pure: no database, no model."""
    settings = {"config_version": thresholds.version, "config_label": thresholds.label}
    if sap.currency != other.currency:
        reason = (
            f"different currencies: {sap.system} {sap.currency}, {other.system} {other.currency}"
        )
        return _not_comparable(reason, settings)
    if sap.as_of != other.as_of:
        reason = (
            f"different dates: {sap.system} as of {sap.as_of.isoformat()}, "
            f"{other.system} as of {other.as_of.isoformat()}"
        )
        return _not_comparable(reason, settings)

    difference = abs(sap.value - other.value)
    tolerance = thresholds.tolerance_for(sap.value, other.value)
    matched = difference <= tolerance
    working = (
        f"{sap.system} {display_amount(sap.value)} - {other.system} {display_amount(other.value)} "
        f"= {display_amount(difference)} {sap.currency}; tolerance {display_amount(tolerance)} "
        f"(the larger of {display_amount(thresholds.tolerance_absolute.value)} and "
        f"{thresholds.tolerance_relative.value * 100:.1f}% of the larger figure); "
        + ("within tolerance" if matched else "outside tolerance")
    )
    details: dict[str, Any] = {
        "value": _exact(cents(difference)),
        "working": working,
        "tolerance": _exact(cents(tolerance)),
        "currency": sap.currency,
        "as_of": sap.as_of.isoformat(),
        **settings,
    }
    status = ReconciliationStatus.MATCHED if matched else ReconciliationStatus.MISMATCH
    return Comparison(status, working, details)


def _not_comparable(reason: str, settings: dict[str, Any]) -> Comparison:
    working = f"not compared: {reason}"
    return Comparison(
        ReconciliationStatus.PENDING,
        working,
        {"not_comparable": reason, "working": working, **settings},
    )


async def record_comparison(
    session: AsyncSession,
    *,
    loan_id: uuid.UUID | None,
    case_id: uuid.UUID | None,
    entity_type: str,
    field_name: str,
    sap: Figure,
    other: Figure,
    evidence: dict[str, Any] | None = None,
    calculation_id: uuid.UUID | None = None,
    thresholds: ThresholdsConfig | None = None,
) -> ReconciliationResult:
    """Store the comparison. Neither value is changed; a repeat with the same values is not stored.

    If the same field was compared before and either value is different now, a new row is added and
    the earlier one stays, so the history of what was found is kept (rule 6).
    """
    if loan_id is None and case_id is None:
        raise ReconciliationError("a comparison needs a loan or a case")
    thresholds = thresholds or get_analysis_config().thresholds
    comparison = compare(sap, other, thresholds)
    source_value, comparison_value = _exact(sap.value), _exact(other.value)

    latest = await session.scalar(
        sa.select(ReconciliationResult)
        .where(
            ReconciliationResult.loan_id.is_not_distinct_from(loan_id),
            ReconciliationResult.case_id.is_not_distinct_from(case_id),
            ReconciliationResult.entity_type == entity_type,
            ReconciliationResult.field_name == field_name,
            ReconciliationResult.source_system == sap.system,
            ReconciliationResult.comparison_system == other.system,
        )
        .order_by(ReconciliationResult.created_at.desc(), ReconciliationResult.id.desc())
        .limit(1)
    )
    if (
        latest is not None
        and latest.source_value == source_value
        and latest.comparison_value == comparison_value
        and (latest.difference_details or {}).get("as_of") == sap.as_of.isoformat()
    ):
        return latest

    result = ReconciliationResult(
        loan_id=loan_id,
        case_id=case_id,
        calculation_id=calculation_id,
        entity_type=entity_type,
        field_name=field_name,
        source_system=sap.system,
        source_value=source_value,
        comparison_system=other.system,
        comparison_value=comparison_value,
        difference_details=comparison.details,
        evidence=evidence,
        reconciliation_status=comparison.status,
    )
    session.add(result)
    await session.flush()
    return result


async def compare_snapshot(
    session: AsyncSession,
    snapshot: LoanFinancialSnapshot,
    other: Figure,
    *,
    case_id: uuid.UUID | None = None,
    evidence: dict[str, Any] | None = None,
    thresholds: ThresholdsConfig | None = None,
) -> ReconciliationResult:
    """Compare a loan's snapshot (the SAP side) with a value the copilot holds."""
    sap = Figure(
        system=snapshot.source_system,
        value=snapshot.amount,
        currency=snapshot.currency_code,
        as_of=snapshot.as_of_date,
    )
    return await record_comparison(
        session,
        loan_id=snapshot.loan_id,
        case_id=case_id,
        entity_type="loan",
        field_name=snapshot.financial_type.value,
        sap=sap,
        other=other,
        evidence={
            **(evidence or {}),
            "snapshot_id": str(snapshot.id),
            "source_table": snapshot.source_table,
            "source_record_key": snapshot.source_record_key,
        },
        thresholds=thresholds,
    )


async def review(
    session: AsyncSession,
    user: CurrentUser,
    result_id: uuid.UUID,
    *,
    status: ReconciliationStatus,
    reason: str | None,
) -> ReconciliationResult:
    """A person's review of a difference: who, when and why. Never overwrites either value."""
    if status not in REVIEW_STATUSES:
        raise ReconciliationError(f"a review sets under_review, resolved or rejected, not {status}")
    result = await session.get(ReconciliationResult, result_id)
    if result is None:
        raise ReconciliationError("no such reconciliation result")
    if result.reconciliation_status not in OPEN_STATUSES:
        raise ReconciliationError(
            f"this difference is already {result.reconciliation_status.value}; "
            "a new comparison starts a new one"
        )
    reason = (reason or "").strip() or None
    if status is not ReconciliationStatus.UNDER_REVIEW and reason is None:
        raise ReconciliationError("resolving or rejecting needs a reason")

    before = result.reconciliation_status
    result.reconciliation_status = status
    result.reviewed_by = uuid.UUID(user.id)
    result.reviewed_at = datetime.now(UTC)
    result.review_reason = reason
    await session.flush()
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action="reconciliation.reviewed",
        entity_type="reconciliation_result",
        entity_id=result.id,
        case_id=result.case_id,
        before={"reconciliation_status": before.value},
        after={"reconciliation_status": status.value},
        reason=reason,
    )
    return result
