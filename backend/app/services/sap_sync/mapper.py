"""Links the copied SAP rows (schema ``sap``) to the common mortgage layer.

SAP and the copilot talk about the same people and loans. This reads the rows the loader copied and
creates, once each, the canonical records both sides can point at:

* ``but000`` partners      -> ``parties`` + ``party_identifiers`` (keyed by SAP client and number)
* ``but020`` + ``adrc``    -> ``party_addresses`` (the address valid today)
* ``vdarl`` loans          -> ``loans`` + ``loan_source_links`` (the whole SAP key, ``sarchiv`` too)
* ``vdgpo`` loan partners  -> ``loan_parties`` (a loan's partners are found through its contract
  number: ``vdgpo.sobjekt`` equals ``vdarl.ranl``)
* ``vdarl`` and ``vzzkoko`` figures -> ``loan_financial_snapshots`` (only values SAP stores itself)

It only adds. A party, loan or link that exists is left exactly as it is, so a person's later edit
is never overwritten and running it again changes nothing. Nothing is written to schema ``sap`` and
nothing here decides anything about a borrower or a loan. Logs and events hold counts, never
names.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import SapBase
from app.db.enums import (
    FinancialType,
    IntegrationEventType,
    LoanPartyRelationship,
    PartyType,
    ProcessingStatus,
)
from app.db.models import (
    IntegrationEvent,
    Loan,
    LoanFinancialSnapshot,
    LoanParty,
    LoanSourceLink,
    Party,
    PartyAddress,
    PartyIdentifier,
)
from app.services.sap_sync.loader import SOURCE_SYSTEM, TARGET_SYSTEM

uuid_t = uuid.UUID

logger = logging.getLogger(__name__)

OPEN_END = date(9999, 12, 31)  # SAP's "no end date"
CENT = Decimal("0.01")
PARTY_TYPES = {"1": PartyType.INDIVIDUAL, "2": PartyType.ORGANIZATION, "3": PartyType.GROUP}
ROLES = {
    "BORROW": LoanPartyRelationship.BORROWER,
    "COBORR": LoanPartyRelationship.CO_BORROWER,
    "GUARAN": LoanPartyRelationship.GUARANTOR,
    "PAYEE": LoanPartyRelationship.PAYEE,
}
# The tables whose copied content decides whether the mapping has anything new to do.
SOURCE_TABLES = ("but000", "but020", "adrc", "vdarl", "vdgpo", "vzzkoko")


@dataclass(frozen=True)
class MapResult:
    status: str  # mapped | unchanged
    parties: int = 0
    addresses: int = 0
    loans: int = 0
    loan_parties: int = 0
    snapshots: int = 0
    skipped: int = 0  # rows that could not be linked (for example a partner that is not in but000)


def _t(name: str) -> sa.Table:
    return SapBase.metadata.tables[f"sap.{name}"]


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _full_name(row: Any) -> str:
    person = " ".join(p.strip() for p in (row.name_first, row.name_last) if p and p.strip())
    return person or (row.name_org1 or "").strip() or f"SAP partner {row.partner}"


async def _content_hash(session: AsyncSession) -> str:
    digest = hashlib.sha256()
    for name in SOURCE_TABLES:
        table = _t(name)
        values = (await session.execute(sa.select(table.c.source_hash))).scalars().all()
        digest.update(name.encode())
        for value in sorted(v or "" for v in values):
            digest.update(value.encode())
    return digest.hexdigest()


async def map_sap_to_common(session: AsyncSession, *, today: date | None = None) -> MapResult:
    """Create the common records for everything copied that has none yet. One transaction's worth:
    the caller commits. Safe to run again."""
    today = today or datetime.now(UTC).date()
    event_id = f"{SOURCE_SYSTEM}:map:{await _content_hash(session)}"
    event = await session.scalar(
        sa.select(IntegrationEvent).where(IntegrationEvent.event_id == event_id)
    )
    if event is not None and event.processing_status is ProcessingStatus.COMPLETED:
        return MapResult("unchanged")
    if event is None:
        event = IntegrationEvent(
            source_system=SOURCE_SYSTEM,
            target_system=TARGET_SYSTEM,
            entity_type="sap.common_layer",
            event_type=IntegrationEventType.UPDATE,
            event_id=event_id,
            processing_status=ProcessingStatus.PROCESSING,
        )
        session.add(event)
        await session.flush()

    skipped = 0
    parties, new_parties = await _map_parties(session)
    addresses = await _map_addresses(session, parties, today)
    loans, new_loans = await _map_loans(session)
    new_loan_parties, skipped = await _map_loan_parties(session, parties, loans)
    snapshots = await _map_snapshots(session, loans, today)

    result = MapResult(
        "mapped", new_parties, addresses, new_loans, new_loan_parties, snapshots, skipped
    )
    event.processing_status = ProcessingStatus.COMPLETED
    event.processed_at = datetime.now(UTC)
    event.payload = {
        "parties": result.parties,
        "addresses": result.addresses,
        "loans": result.loans,
        "loan_parties": result.loan_parties,
        "snapshots": result.snapshots,
        "skipped": result.skipped,
    }
    await session.flush()
    logger.info(
        "SAP link: %d parties, %d addresses, %d loans, %d loan parties, %d snapshots, %d skipped",
        result.parties,
        result.addresses,
        result.loans,
        result.loan_parties,
        result.snapshots,
        result.skipped,
    )
    return result


# --- business partners ------------------------------------------------------------------------


async def _map_parties(session: AsyncSession) -> tuple[dict[tuple[str, str], uuid_t], int]:
    """(client, partner) -> party id for every live partner; the number of parties created."""
    existing = {
        (row.scope, row.identifier_value): row.party_id
        for row in await session.execute(
            sa.select(
                PartyIdentifier.scope, PartyIdentifier.identifier_value, PartyIdentifier.party_id
            ).where(
                PartyIdentifier.source_system == SOURCE_SYSTEM,
                PartyIdentifier.identifier_type == "sap_partner",
            )
        )
    }
    table = _t("but000")
    created = 0
    for row in await session.execute(
        sa.select(table).where(sa.func.coalesce(table.c.xdele, "") == "")
    ):
        key = (row.client, row.partner)
        if key in existing:
            continue
        party = Party(
            party_type=PARTY_TYPES.get((row.type or "").strip(), PartyType.INDIVIDUAL),
            first_name=(row.name_first or None),
            last_name=(row.name_last or None),
            full_name=_full_name(row),
            date_of_birth=row.birthdt,
        )
        session.add(party)
        await session.flush()
        session.add(
            PartyIdentifier(
                party_id=party.id,
                source_system=SOURCE_SYSTEM,
                source_table="BUT000",
                source_record_key={"client": row.client, "partner": row.partner},
                identifier_type="sap_partner",
                scope=row.client,
                identifier_value=row.partner,
            )
        )
        existing[key] = party.id
        created += 1
    await session.flush()
    return existing, created


async def _map_addresses(
    session: AsyncSession, parties: dict[tuple[str, str], uuid_t], today: date
) -> int:
    done = {
        (row.party_id, tuple(sorted((row.source_record_key or {}).items())))
        for row in await session.execute(
            sa.select(PartyAddress.party_id, PartyAddress.source_record_key).where(
                PartyAddress.source_system == SOURCE_SYSTEM
            )
        )
    }
    but020, adrc = _t("but020"), _t("adrc")
    created = 0
    rows = await session.execute(
        sa.select(but020, adrc)
        .select_from(but020.join(adrc, sa.and_(adrc.c.addrnumber == but020.c.addrnumber)))
        .where(sa.or_(adrc.c.date_from.is_(None), adrc.c.date_from <= today))
    )
    best: dict[tuple[str, str, str], Any] = {}
    for row in rows:  # the address in force today: the latest valid-from per partner and number
        key = (row.client, row.partner, row.addrnumber)
        if key not in best or (row.date_from or date.min) > (best[key].date_from or date.min):
            best[key] = row
    for (client, partner, _number), row in best.items():
        party_id = parties.get((client, partner))
        if party_id is None:
            continue
        record_key = {
            "client": client,
            "addrnumber": row.addrnumber,
            "date_from": row.date_from.isoformat() if row.date_from else "",
            "nation": row.nation or "",
        }
        if (party_id, tuple(sorted(record_key.items()))) in done:
            continue
        street = " ".join(p for p in (row.street, row.house_num1) if p)
        session.add(
            PartyAddress(
                party_id=party_id,
                address_type="standard" if row.xdfadr == "X" else "other",
                address_line_1=street or None,
                city=row.city1,
                state=row.region,
                postal_code=row.post_code1,
                country_code=(row.country or None),
                valid_from=row.date_from,
                source_system=SOURCE_SYSTEM,
                source_table="BUT020/ADRC",
                source_record_key=record_key,
            )
        )
        created += 1
    await session.flush()
    return created


# --- loans ------------------------------------------------------------------------------------


async def _map_loans(session: AsyncSession) -> tuple[dict[str, Any], int]:
    """ranl -> loan info for every SAP loan; the number of loans created.

    A contract number that appears under two company codes cannot be told apart from a partner row
    (which has no company code), so such a number is left out of the lookup (``None``).
    """
    links = {
        tuple(sorted((row.source_record_key or {}).items())): row.loan_id
        for row in await session.execute(
            sa.select(LoanSourceLink.source_record_key, LoanSourceLink.loan_id).where(
                LoanSourceLink.source_system == SOURCE_SYSTEM,
                LoanSourceLink.source_table == "VDARL",
            )
        )
    }
    table = _t("vdarl")
    by_ranl: dict[str, Any] = {}
    created = 0
    for row in await session.execute(sa.select(table).order_by(table.c.bukrs, table.c.ranl)):
        record_key = {
            "mandt": row.mandt,
            "bukrs": row.bukrs,
            "sarchiv": row.sarchiv,
            "ranl": row.ranl,
        }
        key = tuple(sorted(record_key.items()))
        loan_id = links.get(key)
        if loan_id is None:
            loan = Loan(display_ref=row.ranl)
            session.add(loan)
            await session.flush()
            session.add(
                LoanSourceLink(
                    loan_id=loan.id,
                    source_system=SOURCE_SYSTEM,
                    source_table="VDARL",
                    source_record_key=record_key,
                    sap_client=row.mandt,
                    company_code=row.bukrs,
                    sarchiv=row.sarchiv,
                    sap_loan_number=row.ranl,
                )
            )
            loan_id = loan.id
            created += 1
        by_ranl[row.ranl] = None if row.ranl in by_ranl else {"loan_id": loan_id, "row": row}
    await session.flush()
    return by_ranl, created


async def _map_loan_parties(
    session: AsyncSession,
    parties: dict[tuple[str, str], uuid_t],
    loans: dict[str, Any],
) -> tuple[int, int]:
    have = {
        (row.loan_id, row.party_id, row.relationship_type, row.effective_from)
        for row in await session.execute(
            sa.select(
                LoanParty.loan_id,
                LoanParty.party_id,
                LoanParty.relationship_type,
                LoanParty.effective_from,
            )
        )
    }
    table = _t("vdgpo")
    created = skipped = 0

    async def add(
        loan_id: Any, party_id: Any, role: Any, primary: bool, start: Any, end: Any
    ) -> None:
        nonlocal created
        if (loan_id, party_id, role, start) in have:
            return
        session.add(
            LoanParty(
                loan_id=loan_id,
                party_id=party_id,
                relationship_type=role,
                is_primary=primary,
                effective_from=start,
                effective_to=None if end is None or end >= OPEN_END else end,
            )
        )
        have.add((loan_id, party_id, role, start))
        created += 1

    for row in await session.execute(sa.select(table).order_by(table.c.sobjekt, table.c.partnr)):
        loan = loans.get(row.sobjekt)
        party_id = parties.get((row.mandt, row.partnr))
        if loan is None or party_id is None:
            skipped += 1
            continue
        role = ROLES.get((row.roletyp or "").strip(), LoanPartyRelationship.OTHER)
        main = loan["row"].rdarnehm == row.partnr and role is LoanPartyRelationship.BORROWER
        await add(loan["loan_id"], party_id, role, main, row.dbebez, row.denbez)

    # A loan's main borrower is always on the loan, even if no partner row lists them.
    for loan in loans.values():
        if loan is None or not loan["row"].rdarnehm:
            continue
        party_id = parties.get((loan["row"].mandt, loan["row"].rdarnehm))
        if party_id is None:
            continue
        listed = any(
            k[0] == loan["loan_id"] and k[1] == party_id and k[2] is LoanPartyRelationship.BORROWER
            for k in have
        )
        if not listed:
            await add(loan["loan_id"], party_id, LoanPartyRelationship.BORROWER, True, None, None)
    await session.flush()
    return created, skipped


# --- financial snapshots ----------------------------------------------------------------------


async def _map_snapshots(session: AsyncSession, loans: dict[str, Any], today: date) -> int:
    """Figures SAP stores itself (never derived ones: those are the servicing record's job)."""
    zzkoko = _t("vzzkoko")
    # The newest condition version of each loan that is already in force.
    newest: dict[tuple[str, str], Any] = {}
    for row in await session.execute(
        sa.select(zzkoko)
        .where(zzkoko.c.dguel_kk <= today)
        .order_by(zzkoko.c.dguel_kk, zzkoko.c.nlfd_ang)
    ):
        newest[(row.bukrs, row.rkey1)] = row
    created = 0
    for ranl, loan in loans.items():
        if loan is None:
            continue
        loan_row, loan_id = loan["row"], loan["loan_id"]
        currency = (loan_row.santwhr or "").strip()
        if not currency:
            continue
        condition = newest.get((loan_row.bukrs, ranl))
        figures: list[tuple[FinancialType, Decimal | None, str, dict[str, str]]] = [
            (
                FinancialType.COMMITMENT_AMOUNT,
                loan_row.bzusage,
                "VDARL",
                {
                    "mandt": loan_row.mandt,
                    "bukrs": loan_row.bukrs,
                    "sarchiv": loan_row.sarchiv,
                    "ranl": ranl,
                },
            ),
        ]
        if condition is not None:
            key = {
                "mandt": condition.mandt,
                "bukrs": condition.bukrs,
                "sanlf": condition.sanlf,
                "rkey1": condition.rkey1,
                "dguel_kk": condition.dguel_kk.isoformat(),
                "nlfd_ang": condition.nlfd_ang,
            }
            figures += [
                (FinancialType.ORIGINAL_AMOUNT, condition.orig_credit_sum, "VZZKOKO", key),
                (FinancialType.CURRENT_LOAN_AMOUNT, condition.curr_credit_sum, "VZZKOKO", key),
                (FinancialType.SCHEDULED_PAYMENT, condition.bzahlung, "VZZKOKO", key),
            ]
        for kind, amount, table, key in figures:
            if amount is None:
                continue
            amount = _cents(amount)
            latest = await session.scalar(
                sa.select(LoanFinancialSnapshot)
                .where(
                    LoanFinancialSnapshot.loan_id == loan_id,
                    LoanFinancialSnapshot.financial_type == kind,
                    LoanFinancialSnapshot.source_system == SOURCE_SYSTEM,
                    LoanFinancialSnapshot.source_table == table,
                )
                .order_by(
                    LoanFinancialSnapshot.as_of_date.desc(), LoanFinancialSnapshot.created_at.desc()
                )
                .limit(1)
            )
            if latest is not None and latest.amount == amount and latest.currency_code == currency:
                continue  # SAP still says the same: no new snapshot
            if latest is not None and latest.as_of_date == today:
                continue  # one figure per day; a later run picks the change up
            session.add(
                LoanFinancialSnapshot(
                    loan_id=loan_id,
                    financial_type=kind,
                    amount=amount,
                    currency_code=currency,
                    as_of_date=today,
                    source_system=SOURCE_SYSTEM,
                    source_table=table,
                    source_record_key=key,
                )
            )
            created += 1
    await session.flush()
    return created
