"""Application statuses and who may move them (docs/state-machines.md).

``cases.status`` is the only place a status is kept, and every move is written to
``case_status_history`` and the audit log.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import CaseStatus as S
from app.db.models import Case, CaseStatusChange
from app.services import audit

ALLOWED: dict[S, frozenset[S]] = {
    S.OPEN: frozenset({S.OUTCOME_RECORDED}),  # a case staff created
    S.DRAFT: frozenset({S.SUBMITTED}),
    S.SUBMITTED: frozenset({S.CHECKING_DOCUMENTS, S.WITH_OUR_TEAM, S.WITHDRAWN}),
    S.CHECKING_DOCUMENTS: frozenset({S.WITH_OUR_TEAM, S.WITHDRAWN}),
    S.WITH_OUR_TEAM: frozenset(
        {S.MORE_INFORMATION_NEEDED, S.WAITING_FOR_RESPONSE, S.OUTCOME_RECORDED, S.WITHDRAWN}
    ),
    S.MORE_INFORMATION_NEEDED: frozenset({S.CHECKING_DOCUMENTS, S.WITH_OUR_TEAM, S.WITHDRAWN}),
    S.WAITING_FOR_RESPONSE: frozenset({S.WITH_OUR_TEAM, S.WITHDRAWN}),
    S.OUTCOME_RECORDED: frozenset({S.WITH_OUR_TEAM, S.OPEN}),
    S.WITHDRAWN: frozenset(),  # a borrower starts a new application instead
}

# What the borrower is shown. None of these states or suggests an outcome.
BORROWER_LABEL: dict[S, str] = {
    S.OPEN: "With our team",
    S.DRAFT: "Draft",
    S.SUBMITTED: "Submitted",
    S.CHECKING_DOCUMENTS: "Checking documents",
    S.WITH_OUR_TEAM: "With our team",
    S.MORE_INFORMATION_NEEDED: "More information needed",
    S.WAITING_FOR_RESPONSE: "Waiting for your response",
    S.OUTCOME_RECORDED: "Outcome recorded",
    S.WITHDRAWN: "Withdrawn",
}


class StatusError(Exception):
    """A move the status does not allow."""


async def move(
    session: AsyncSession,
    case: Case,
    to: S,
    *,
    actor_id: uuid.UUID | None,
    role: str,
    reason: str | None = None,
) -> None:
    current = S(case.status)
    if to is current:
        return
    if to not in ALLOWED[current]:
        raise StatusError(
            f"This application is '{BORROWER_LABEL[current]}', so it cannot be moved to "
            f"'{BORROWER_LABEL[to]}'."
        )
    case.status = to
    case.last_activity_at = datetime.now(UTC)
    session.add(
        CaseStatusChange(
            case_id=case.id,
            from_status=current.value,
            to_status=to.value,
            reason=reason,
            actor_id=actor_id,
        )
    )
    await audit.record(
        session,
        actor_id=actor_id,
        role=role,
        action="case.status_changed",
        entity_type="case",
        entity_id=case.id,
        case_id=case.id,
        before={"status": current.value},
        after={"status": to.value},
        reason=reason,
    )
    await session.flush()
