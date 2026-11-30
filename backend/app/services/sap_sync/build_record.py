"""``python -m app.services.sap_sync.build_record CONTRACT [--case LM-0001] [--reference DATE]``

Works out a SAP loan's servicing record from the copied SAP tables and prints each figure with its
working. With ``--case`` it also writes the record to that loss mitigation case (and links the case
to the loan); without it nothing is written. ``--company`` picks the loan when the contract number
exists under more than one company code. Prints loan figures only, never a name. Exit code 0 on
success, 1 when the record cannot be built (and why).
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, date, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Case, LoanSourceLink
from app.db.session import get_sessionmaker
from app.services.sap_sync.loader import SOURCE_SYSTEM
from app.services.sap_sync.loan_record import (
    RecordConflict,
    SapDataIncomplete,
    build_loan_record,
    derive,
    get_config,
    read_inputs,
)


def _option(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None


async def _find_loan(session: AsyncSession, contract: str, company: str | None) -> LoanSourceLink:
    query = sa.select(LoanSourceLink).where(
        LoanSourceLink.source_system == SOURCE_SYSTEM,
        LoanSourceLink.source_table == "VDARL",
        LoanSourceLink.sap_loan_number == contract,
    )
    if company:
        query = query.where(LoanSourceLink.company_code == company)
    links = (await session.scalars(query)).all()
    if not links:
        raise SapDataIncomplete(f"no SAP loan {contract}: run the load first")
    if len(links) > 1:
        raise SapDataIncomplete(f"{contract} exists under several company codes: pass --company")
    return links[0]


async def _run(argv: list[str]) -> int:
    contract = next((a for a in argv if not a.startswith("--") and a not in _values(argv)), None)
    if contract is None:
        print(__doc__)
        return 1
    case_ref, company = _option(argv, "--case"), _option(argv, "--company")
    reference_text = _option(argv, "--reference")
    reference = date.fromisoformat(reference_text) if reference_text else datetime.now(UTC).date()
    config = get_config()
    async with get_sessionmaker()() as session, session.begin():
        try:
            link = await _find_loan(session, contract, company)
            if case_ref is None:
                derived = derive(
                    await read_inputs(session, link.loan_id, reference, config), reference, config
                )
                print(f"SAP loan {contract} as of {reference.isoformat()} (nothing written):")
                for name, value in derived.figures().items():
                    print(f"  {name:19} {value:>12}  {derived.working.get(name, '')}")
                return 0
            case = await session.scalar(sa.select(Case).where(Case.case_ref == case_ref))
            if case is None:
                print(f"no case {case_ref}")
                return 1
            result = await build_loan_record(
                session, case.id, link.loan_id, reference_date=reference, config=config
            )
            print(f"{result.status}: {case_ref} now has the SAP record of {contract}")
            return 0
        except (SapDataIncomplete, RecordConflict) as exc:
            print(f"cannot build: {exc}")
            return 1


def _values(argv: list[str]) -> set[str]:
    return {argv[i + 1] for i, a in enumerate(argv[:-1]) if a.startswith("--")}


def main(argv: list[str]) -> int:
    return asyncio.run(_run(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
