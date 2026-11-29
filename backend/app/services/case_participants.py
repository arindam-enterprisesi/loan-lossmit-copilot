"""Keeps a case's participants (parties) in step with its ``borrower_names`` profile.

``cases.borrower_names`` is still what the services and the API read. Each time the profile is
saved, the same names are written as ``parties`` and ``case_participants`` too, so the SAP
replica and the copilot can refer to the same people. The first name is the primary borrower and
the rest are co-borrowers, in the order entered (``position``).

Parties are not merged across cases: the same name on two cases is not proof of one person. A
party that SAP knows (it has an identifier) or that anything else points at is never deleted when
a name is edited out of a case.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ParticipantRole, PartyType
from app.db.models import (
    Case,
    CaseParticipant,
    LoanParty,
    Party,
    PartyAddress,
    PartyIdentifier,
)


def distinct_names(names: list[str]) -> list[str]:
    """The names trimmed, blanks dropped, repeats removed, in the order given."""
    return list(dict.fromkeys(name.strip() for name in names if name.strip()))


async def _is_referenced(session: AsyncSession, party_id: object) -> bool:
    for model in (CaseParticipant, LoanParty, PartyIdentifier, PartyAddress):
        found = await session.execute(
            sa.select(sa.literal(1)).where(model.party_id == party_id).limit(1)
        )
        if found.first() is not None:
            return True
    return False


async def sync_participants(session: AsyncSession, case: Case, names: list[str]) -> None:
    """Make the case's participants match ``names``, reusing a party that already has the name."""
    desired = distinct_names(names)
    rows = (
        await session.execute(
            sa.select(CaseParticipant, Party)
            .join(Party, Party.id == CaseParticipant.party_id)
            .where(CaseParticipant.case_id == case.id)
            .order_by(CaseParticipant.position)
        )
    ).all()
    by_name: dict[str, Party] = {}
    for _participant, party in rows:
        by_name.setdefault(party.full_name, party)
    before = {party.id for _participant, party in rows}

    await session.execute(
        sa.delete(CaseParticipant).where(CaseParticipant.case_id == case.id),
        execution_options={"synchronize_session": False},
    )
    await session.flush()

    kept = set()
    for position, name in enumerate(desired):
        existing = by_name.get(name)
        if existing is not None:
            party = existing
        else:
            party = Party(
                party_type=PartyType.INDIVIDUAL, full_name=name, created_by=case.created_by
            )
            session.add(party)
            await session.flush()
        kept.add(party.id)
        session.add(
            CaseParticipant(
                case_id=case.id,
                party_id=party.id,
                participant_role=(
                    ParticipantRole.BORROWER if position == 0 else ParticipantRole.CO_BORROWER
                ),
                is_primary=position == 0,
                position=position,
            )
        )
    await session.flush()

    for party_id in before - kept:
        if not await _is_referenced(session, party_id):
            await session.execute(
                sa.delete(Party).where(Party.id == party_id),
                execution_options={"synchronize_session": False},
            )
