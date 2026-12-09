"""Made-up Barbados personal loan applicants and their documents.

``python -m synthetic.barbados`` (from ``data/``) writes the PDFs to
``synthetic/rendered/barbados/<person>/``. Every person, employer and number is invented; the
national registration numbers match ``backend/config/synthetic_bureau.yaml``.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from synthetic.layout import Page, build_pdf

OUT = Path(__file__).resolve().parent / "rendered" / "barbados"


@dataclass(frozen=True)
class Applicant:
    slug: str
    name: str
    born: str  # day first
    born_iso: str
    id_number: str
    address: str
    employer: str
    position: str
    started: str  # day first
    started_iso: str
    gross: Decimal
    net: Decimal
    housing: str
    household: int
    debts: tuple[dict[str, str], ...]
    amount: str
    term: int
    purpose: str
    story: str


APPLICANTS = (
    Applicant(
        "marcus_alleyne", "Marcus Alleyne", "01/05/1990", "1990-05-01", "900501-0011",
        "14 Coral Ridge, Christ Church", "Atlantic Logistics Ltd", "Operations Supervisor",
        "03/02/2020", "2020-02-03", Decimal("5000.00"), Decimal("3900.00"), "1000.00", 2,
        ({"kind": "loan", "monthly_payment": "400.00", "balance": "3000.00"},),
        "20000.00", 60, "home_improvement", "Within the limits; above BBD 20,000 of borrowing.",
    ),
    Applicant(
        "shanelle_greenidge", "Shanelle Greenidge", "14/02/1985", "1985-02-14", "850214-0022",
        "7 Hastings Gap, Christ Church", "Southern Palms Resort", "Front Office Manager",
        "15/06/2018", "2018-06-15", Decimal("4200.00"), Decimal("3300.00"), "700.00", 1,
        (
            {"kind": "loan", "monthly_payment": "900.00", "balance": "9500.00"},
            {"kind": "credit_card", "monthly_payment": "210.00", "balance": "4200.00"},
        ),
        "15000.00", 48, "debt_consolidation", "High existing debt: exceptions to review.",
    ),
    Applicant(
        "trevor_boyce", "Trevor Boyce", "30/09/1978", "1978-09-30", "780930-0033",
        "22 Fairfield Road, St Michael", "Boyce and Sons Hardware", "Sales Clerk",
        "10/01/2022", "2022-01-10", Decimal("3000.00"), Decimal("2500.00"), "600.00", 3,
        ({"kind": "loan", "monthly_payment": "520.00", "balance": "6000.00"},),
        "8000.00", 36, "vehicle", "Recent arrears and a low score: outside policy.",
    ),
)  # fmt: skip


def _pdf(title: str, lines: list[str]) -> bytes:
    page = Page()
    for line in lines:
        page.line(line)
    page.footer("Page 1 of 1")
    return build_pdf([page], title=title)


def documents(a: Applicant, as_of: date | None = None) -> dict[str, bytes]:
    """File name -> PDF bytes for one applicant. Dated shortly before ``as_of`` (today), so the
    documents stay recent whenever the demo is run."""
    today = as_of or date.today()
    paid = today - timedelta(days=7)
    from_day = paid - timedelta(days=29)
    rent_day, spend_day = paid - timedelta(days=2), paid - timedelta(days=1)
    credit_day = paid - timedelta(days=3)
    deductions = a.gross - a.net
    opening = Decimal("2100.00")
    rent = Decimal(a.housing)
    spend = Decimal("850.00")
    after_pay = opening + a.net
    after_rent = after_pay - rent
    closing = after_rent - spend
    return {
        "national_id.pdf": _pdf(
            "National ID",
            [
                "BARBADOS NATIONAL IDENTIFICATION CARD",
                f"Name: {a.name}",
                f"Date of birth: {a.born}",
                f"National registration number: {a.id_number}",
                "Expiry date: 31/12/2031",
            ],
        ),
        "proof_of_address.pdf": _pdf(
            "Proof of address",
            [
                "PROOF OF ADDRESS",
                "Issued by: Island Light and Power",
                f"Name: {a.name}",
                f"Address: {a.address}",
                f"Date: {today - timedelta(days=22):%d/%m/%Y}",
            ],
        ),
        "job_letter.pdf": _pdf(
            "Job letter",
            [
                "EMPLOYMENT CONFIRMATION LETTER",
                f"Letter date: {today - timedelta(days=17):%d/%m/%Y}",
                f"Employer: {a.employer}",
                f"Employee: {a.name}",
                f"Position: {a.position}",
                f"Employment start date: {a.started}",
                "Employment status: Permanent",
                f"Monthly salary: {a.gross:,.2f}",
            ],
        ),
        "payslip.pdf": _pdf(
            "Payslip",
            [
                a.employer,
                "EARNINGS STATEMENT",
                f"Employee: {a.name}",
                f"Pay period: {from_day:%d/%m/%Y} to {paid:%d/%m/%Y}",
                f"Pay date: {paid:%d/%m/%Y}",
                "Pay frequency: Monthly",
                "EARNINGS current year-to-date",
                f"Regular {a.gross:,.2f} {a.gross * 11:,.2f}",
                f"Gross Pay {a.gross:,.2f} {a.gross * 11:,.2f}",
                f"Total Deductions {deductions:,.2f} {deductions * 11:,.2f}",
                f"Net Pay {a.net:,.2f}",
            ],
        ),
        "bank_statement.pdf": _pdf(
            "Bank statement",
            [
                "Caribbean Mutual Bank",
                "STATEMENT OF ACCOUNT",
                f"Account holder: {a.name}",
                "Account ending 4821",
                f"Statement period: {from_day} to {paid}",
                f"Opening balance {opening:,.2f}",
                f"{credit_day} PAYROLL {a.employer.upper()} {a.net:,.2f} {after_pay:,.2f}",
                f"{rent_day} RENT -{rent:,.2f} {after_rent:,.2f}",
                f"{spend_day} GROCERIES AND UTILITIES -{spend:,.2f} {closing:,.2f}",
                f"Total deposits and credits {a.net:,.2f}",
                f"Total withdrawals and debits {rent + spend:,.2f}",
                f"Closing balance {closing:,.2f}",
            ],
        ),
    }


def answers(a: Applicant) -> dict[str, object]:
    """What this applicant would type into the form."""
    return {
        "full_name": a.name,
        "date_of_birth": a.born_iso,
        "national_id_number": a.id_number,
        "address": a.address,
        "resident": True,
        "employer_name": a.employer,
        "employment_type": "permanent",
        "employment_start_date": a.started_iso,
        "household_size": a.household,
        "monthly_gross_income": f"{a.gross:.2f}",
        "monthly_net_income": f"{a.net:.2f}",
        "housing_cost": a.housing,
        "living_costs": "0.00",
        "debts": list(a.debts),
        "politically_exposed": False,
    }


def write(out: Path = OUT) -> list[Path]:
    written = []
    for applicant in APPLICANTS:
        folder = out / applicant.slug
        folder.mkdir(parents=True, exist_ok=True)
        for name, data in documents(applicant).items():
            (folder / name).write_bytes(data)
            written.append(folder / name)
    return written


if __name__ == "__main__":
    files = write()
    sys.stdout.write(f"Wrote {len(files)} synthetic documents to {OUT}\n")
