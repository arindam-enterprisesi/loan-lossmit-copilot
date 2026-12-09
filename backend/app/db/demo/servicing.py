"""A synthetic servicer register: the loans a borrower's hardship request can be matched to.

It stands in for the servicer's system, like ``loan_record``. Every figure is invented.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ServicingAccount


def _record(balance: str, payment: str, principal: str, escrow: str, due: str, months: int,
            past_due: str) -> dict[str, Any]:  # fmt: skip
    return {
        "investor": "Sample Investor A",
        "unpaid_principal_balance": balance,
        "monthly_payment": payment,
        "principal_and_interest": principal,
        "escrow": escrow,
        "next_due_date": due,
        "months_delinquent": months,
        "past_due_amount": past_due,
    }


ACCOUNTS: tuple[tuple[str, str, date, str, dict[str, Any]], ...] = (
    (
        "8800412288",
        "Angela Whitfield",
        date(1986, 4, 17),
        "45420",
        _record("212400.00", "1720.00", "1298.40", "421.60", "2026-11-01", 2, "3440.00"),
    ),
    (
        "8800550031",
        "Marcia Bennett",
        date(1979, 9, 3),
        "43215",
        _record("164850.00", "1385.00", "1043.20", "341.80", "2026-10-01", 3, "4155.00"),
    ),
)


async def seed_servicing_accounts(session: AsyncSession) -> None:
    """Insert the register's loans that are missing. The caller commits."""
    for loan_number, name, born, postal, record in ACCOUNTS:
        await session.execute(
            insert(ServicingAccount)
            .values(
                loan_number=loan_number,
                borrower_name=name,
                date_of_birth=born,
                postal_code=postal,
                record=record,
            )
            .on_conflict_do_nothing()
        )
