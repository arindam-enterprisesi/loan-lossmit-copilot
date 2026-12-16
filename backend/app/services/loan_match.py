"""A person confirms which loan a hardship request is about. Nothing about the loan is attached
before that, and the borrower is never told whether their details matched.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.demo.loan_record import seed_loan_record
from app.db.enums import CaseStatus, EmploymentType, MatchStatus, Pillar
from app.db.models import Case, LoanMatchRequest, LoanRecord, ServicingAccount
from app.services import audit, case_participants
from app.services.portal import PortalError
from app.services.security import CurrentUser


async def confirm(
    session: AsyncSession, user: CurrentUser, case: Case, loan_number: str | None
) -> None:
    """Attach the loan record. ``loan_number`` links a loan by hand; without it the quiet match
    is confirmed. The caller starts the pipeline, which commits."""
    if case.pillar != Pillar.LOSS_MITIGATION:
        raise PortalError("not_found", "Case not found", 404)
    if await session.scalar(sa.select(LoanRecord.id).where(LoanRecord.case_id == case.id)):
        raise PortalError("already_linked", "This case already has a loan record.")
    match = await session.scalar(
        sa.select(LoanMatchRequest).where(LoanMatchRequest.case_id == case.id)
    )
    number = (loan_number or "").strip()
    if number:
        account = await session.scalar(
            sa.select(ServicingAccount).where(ServicingAccount.loan_number == number)
        )
    elif match is not None and match.account_id:
        account = await session.get(ServicingAccount, match.account_id)
    else:
        account = None
    if account is None:
        raise PortalError(
            "no_match", "No loan matches. Enter the loan number to link it by hand.", 422
        )
    other = await session.scalar(
        sa.select(Case.case_ref)
        .join(LoanRecord, LoanRecord.case_id == Case.id)
        .where(
            LoanRecord.loan_id == account.loan_number,
            Case.id != case.id,
            Case.status != CaseStatus.OUTCOME_RECORDED,
        )
        .limit(1)
    )
    if other is not None:
        raise PortalError("already_open", f"This loan already has an open case: {other}.")

    await seed_loan_record(session, case.id, {**account.record, "loan_id": account.loan_number})
    if match is None:
        match = LoanMatchRequest(
            case_id=case.id,
            loan_number=account.loan_number,
            date_of_birth=account.date_of_birth,
            postal_code=account.postal_code,
        )
        session.add(match)
    match.account_id = account.id
    match.status = MatchStatus.CONFIRMED
    match.confirmed_by = uuid.UUID(user.id)
    match.confirmed_at = datetime.now(UTC)
    if not case.borrower_names:
        case.borrower_names = [account.borrower_name]
        await case_participants.sync_participants(session, case, case.borrower_names)
    if case.employment_type is None:
        case.employment_type = EmploymentType.WAGE_EARNER
    case.last_activity_at = datetime.now(UTC)
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action="loan_match.confirmed",
        entity_type="loan_match_request",
        entity_id=match.id,
        case_id=case.id,
        after={"linked_by_hand": bool(number)},
    )
    await session.flush()
