"""What the personal loan checks read: declared answers, documented values, the bureau report
and what a person recorded. Every documented value keeps where it was read (CLAUDE.md rule 2).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import (
    CheckKind,
    CheckResult,
    DocumentStatus,
    FileNoteKind,
    ProposalStatus,
    ReviewStatus,
)
from app.db.models import (
    Application,
    ApplicationVersion,
    Case,
    Document,
    ExtractionRun,
    FileNote,
    LoanTermProposal,
    VerificationCheck,
)
from app.db.models import Field as FieldRow
from app.services import bureau
from app.services.credit_policy import get_pack
from app.services.normalize import parse_amount, parse_date
from app.services.personal_loan import Inputs
from app.services.portal_config import get_portal_config

CENT = Decimal("0.01")
ZERO = Decimal(0)
READ = (DocumentStatus.NEEDS_REVIEW, DocumentStatus.REVIEWED)
SECURED_DEBTS = frozenset({"mortgage"})


@dataclass(frozen=True)
class ReadDocument:
    document: Document
    fields: dict[str, FieldRow]

    def value(self, name: str) -> str | None:
        row = self.fields.get(name)
        if row is None or row.review_status == ReviewStatus.REJECTED:
            return None
        return row.normalized_value or row.value

    def evidence(self, name: str) -> dict[str, Any]:
        row = self.fields.get(name)
        return {
            "type": "document_field",
            "document_id": str(self.document.id),
            "field": name,
            "lines": list(row.line_refs or []) if row is not None else [],
        }


@dataclass(frozen=True)
class FileFacts:
    inputs: Inputs
    answers: dict[str, Any]
    comparisons: list[dict[str, Any]] = field(default_factory=list)
    sources: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    documents_pending: int = 0
    documents_failed: int = 0
    debts: list[dict[str, Any]] = field(default_factory=list)  # each can be marked as paid off


async def notes_of(session: AsyncSession, case_id: uuid.UUID) -> dict[tuple[str, str], FileNote]:
    """The newest note about each thing. Notes are added, never changed."""
    rows = await session.scalars(
        sa.select(FileNote)
        .where(FileNote.case_id == case_id)
        .order_by(FileNote.created_at, FileNote.id)
    )
    return {(row.kind.value, row.item_key): row for row in rows}


async def latest_answers(session: AsyncSession, case_id: uuid.UUID) -> tuple[int, dict[str, Any]]:
    row = await session.scalar(
        sa.select(ApplicationVersion)
        .where(ApplicationVersion.case_id == case_id)
        .order_by(ApplicationVersion.version.desc())
        .limit(1)
    )
    return (row.version, dict(row.answers)) if row is not None else (0, {})


async def documents_in_use(session: AsyncSession, case_id: uuid.UUID) -> list[Document]:
    rows = await session.scalars(
        sa.select(Document).where(Document.case_id == case_id).order_by(Document.created_at)
    )
    return list(rows)


async def read_documents(
    session: AsyncSession, documents: list[Document]
) -> dict[str, list[ReadDocument]]:
    """The read documents of a case by type, each with the fields of its active extraction."""
    ids = [d.id for d in documents if d.status in READ]
    by_document: dict[uuid.UUID, dict[str, FieldRow]] = {i: {} for i in ids}
    if ids:
        rows = await session.scalars(
            sa.select(FieldRow)
            .join(ExtractionRun, ExtractionRun.id == FieldRow.run_id)
            .where(FieldRow.document_id.in_(ids), ExtractionRun.active.is_(True))
        )
        for row in rows:
            by_document[row.document_id][row.name] = row
    found: dict[str, list[ReadDocument]] = {}
    for document in documents:
        if document.id in by_document and document.doc_type:
            found.setdefault(document.doc_type, []).append(
                ReadDocument(document, by_document[document.id])
            )
    return found


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return parse_amount(str(value))


def _date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    return parse_date(str(value), day_first=True) if value else None


def monthly_factor(frequency: str | None) -> Decimal:
    """How many of a payslip's periods make a month."""
    text = (frequency or "").lower().replace("-", "").replace(" ", "")
    if "biweek" in text or "fortnight" in text:
        return Decimal(26) / Decimal(12)
    if "semi" in text or "twice" in text:
        return Decimal(2)
    if "week" in text:
        return Decimal(52) / Decimal(12)
    return Decimal(1)


def _average(values: list[Decimal]) -> Decimal:
    return (sum(values, ZERO) / len(values)).quantize(CENT, rounding=ROUND_HALF_UP)


def _pay(
    slips: list[ReadDocument],
) -> tuple[Decimal | None, Decimal, Decimal | None, list[dict[str, Any]]]:
    """(base gross, variable, net) a month, averaged over the payslips read."""
    base: list[Decimal] = []
    variable: list[Decimal] = []
    net: list[Decimal] = []
    evidence: list[dict[str, Any]] = []
    for slip in slips:
        gross = _decimal(slip.value("gross_pay_current"))
        take_home = _decimal(slip.value("net_pay_current"))
        if gross is None or take_home is None:
            continue
        factor = monthly_factor(slip.value("pay_frequency"))
        extra = sum(
            (
                _decimal(slip.value(name)) or ZERO
                for name in ("earnings_overtime_current", "earnings_bonus_current")
            ),
            ZERO,
        )
        base.append((gross - extra) * factor)
        variable.append(extra * factor)
        # Take-home without the variable part, in proportion, so it is not counted twice.
        share = (gross - extra) / gross if gross else Decimal(1)
        net.append(take_home * factor * share)
        evidence += [slip.evidence("gross_pay_current"), slip.evidence("net_pay_current")]
    if not base:
        return None, ZERO, None, []
    return _average(base), _average(variable), _average(net), evidence


def _declared_totals(debts: list[dict[str, Any]]) -> tuple[Decimal, Decimal]:
    """(monthly payments, unsecured balance) of the debts the borrower listed."""
    payments = sum((_decimal(d.get("monthly_payment")) or ZERO for d in debts), ZERO)
    unsecured = sum(
        (_decimal(d.get("balance")) or ZERO for d in debts if d.get("kind") not in SECURED_DEBTS),
        ZERO,
    )
    return payments, unsecured


def _bureau_totals(debts: list[Any]) -> tuple[Decimal, Decimal]:
    payments = sum((d.monthly_payment for d in debts), ZERO)
    unsecured = sum((d.balance for d in debts if d.kind not in SECURED_DEBTS), ZERO)
    return payments, unsecured


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _same_text(a: str, b: str) -> bool:
    first, second = _words(a), _words(b)
    if not first or not second:
        return False
    smaller = min(len(first), len(second))
    return len(first & second) / smaller >= 0.8  # word overlap, not a lending threshold


def _compare(
    key: str,
    label: str,
    declared: Any,
    documented: Any,
    evidence: list[dict[str, Any]],
    same: bool | None = None,
) -> dict[str, Any]:
    if declared in (None, "") or documented in (None, ""):
        status = "not_available"
    else:
        matches = _same_text(str(declared), str(documented)) if same is None else same
        status = "matches" if matches else "differs"
    return {
        "key": key,
        "label": label,
        "declared": None if declared is None else str(declared),
        "documented": None if documented is None else str(documented),
        "status": status,
        "evidence": evidence,
    }


# Which field of each kind of document says how old it is.
DATED = {
    "pay_stub": ("pay_date", "pay_period_end"),
    "proof_of_address": ("issue_date",),
    "job_letter": ("letter_date",),
    "bank_statement": ("statement_period_end",),
}


def newest_date(documents: list[ReadDocument], names: tuple[str, ...]) -> date | None:
    """The latest of the dates the documents carry, each taken from the first field that has one."""
    found: list[date] = []
    for document in documents:
        for name in names:
            dated = _date(document.value(name))
            if dated is not None:
                found.append(dated)
                break
    return max(found, default=None)


def _by_date(documents: list[ReadDocument], names: tuple[str, ...]) -> list[ReadDocument]:
    """Oldest first by the date each carries, so the last is the newest, not the last upload."""
    return sorted(documents, key=lambda d: newest_date([d], names) or date.min)


def _recent(slips: list[ReadDocument], reference: date) -> list[ReadDocument]:
    """The payslips within the age limit; all of them if none is (the age rule then says so)."""
    limit = get_pack().value("payslip_max_age_days", reference)
    if limit is None:
        return slips
    recent = [
        s
        for s in slips
        if (dated := newest_date([s], DATED["pay_stub"])) and (reference - dated).days <= int(limit)
    ]
    return recent or slips


def _credits(statements: list[ReadDocument]) -> list[tuple[Decimal, dict[str, Any]]]:
    """Money paid into the account, from every statement read, with where each was read."""
    found = []
    for statement in statements:
        for name in statement.fields:
            match = re.fullmatch(r"(txn_\d+)_amount", name)
            amount = _decimal(statement.value(name)) if match else None
            if amount is not None and amount > 0:
                found.append((amount, statement.evidence(name)))
    return found


def _salary_seen(
    slips: list[ReadDocument], statements: list[ReadDocument], tolerance: Decimal
) -> dict[str, Any]:
    """Whether take-home pay on a payslip shows up as money paid into the account."""
    pays = [p for s in slips if (p := _decimal(s.value("net_pay_current")))]
    credits = _credits(statements)
    seen = next(
        (
            (amount, evidence)
            for amount, evidence in credits
            for pay in pays
            if abs(amount - pay) <= pay * tolerance
        ),
        None,
    )
    documented = None
    if pays and statements:
        documented = f"{seen[0]:,.2f} paid in" if seen else "no payment of that size"
    return _compare(
        "salary_in_account",
        "Take-home pay seen in the bank account",
        f"{pays[-1]:,.2f} on the payslip" if pays else None,
        documented,
        [seen[1]] if seen else [],
        same=seen is not None,
    )


async def current_terms(
    session: AsyncSession, case_id: uuid.UUID, application: Application
) -> tuple[Decimal | None, int | None, LoanTermProposal | None]:
    """The accepted revised terms if there are any, otherwise what was asked for."""
    accepted = await session.scalar(
        sa.select(LoanTermProposal)
        .where(
            LoanTermProposal.case_id == case_id,
            LoanTermProposal.status == ProposalStatus.ACCEPTED,
        )
        .order_by(LoanTermProposal.created_at.desc())
        .limit(1)
    )
    if accepted is not None:
        return accepted.amount, accepted.term_months, accepted
    return application.amount, application.term_months, None


async def gather(session: AsyncSession, case: Case) -> FileFacts:
    application = await session.scalar(sa.select(Application).where(Application.case_id == case.id))
    if application is None:
        raise LookupError("the case has no application")
    _, answers = await latest_answers(session, case.id)
    documents = await documents_in_use(session, case.id)
    read = await read_documents(session, documents)
    reference = case.reference_date or datetime.now(UTC).date()
    sources: dict[str, list[dict[str, Any]]] = {}

    slips = _recent(read.get("pay_stub", []), reference)
    gross, variable, net, pay_evidence = _pay(slips)
    sources["gross_income"] = sources["net_income"] = pay_evidence

    identity = [*read.get("national_id", []), *read.get("passport", [])]
    proof = _by_date(read.get("proof_of_address", []), DATED["proof_of_address"])
    letters = _by_date(read.get("job_letter", []), DATED["job_letter"])
    letter = letters[-1] if letters else None
    started = _date(letter.value("employment_start_date")) if letter else None
    if started and letter:
        sources["months_employed"] = [letter.evidence("employment_start_date")]
    started = started or _date(answers.get("employment_start_date"))
    months = None
    if started:
        months = (reference.year - started.year) * 12 + reference.month - started.month
        months = max(months - (1 if reference.day < started.day else 0), 0)

    missing = [
        f"{spec.label} has not been read yet."
        for spec in get_portal_config().products["personal_loan"].documents
        if not any(read.get(t) for t in spec.types)
    ]

    record = bureau.lookup(answers.get("national_id_number"))
    declared_debts = answers.get("debts") or []
    declared_payments, declared_unsecured = _declared_totals(declared_debts)
    bureau_debts = list(record.debts) if record is not None else []
    bureau_payments, bureau_unsecured = _bureau_totals(bureau_debts)
    if record is not None:
        sources["credit_score"] = [{"type": "bureau", "id": answers.get("national_id_number")}]

    checks = (
        await session.scalars(
            sa.select(VerificationCheck)
            .where(VerificationCheck.case_id == case.id)
            .order_by(VerificationCheck.created_at, VerificationCheck.id)
        )
    ).all()
    latest_check = {c.kind: c for c in checks}
    # Other income counts only as far as a person recorded proof of it.
    declared_other = _decimal(answers.get("monthly_other_income")) or ZERO
    income_check = latest_check.get(CheckKind.OTHER_INCOME)
    proven_other = ZERO
    if income_check is not None and income_check.result == CheckResult.CLEAR:
        proven_other = min(income_check.amount or ZERO, declared_other)

    listed = (
        [
            {"label": f"{d.lender} ({d.kind.replace('_', ' ')})", "kind": d.kind,
             "monthly_payment": d.monthly_payment, "balance": d.balance, "source": "bureau"}
            for d in record.debts
        ]
        if record is not None
        else [
            {"label": str(d.get("kind") or "debt").replace("_", " "), "kind": d.get("kind"),
             "monthly_payment": _decimal(d.get("monthly_payment")) or ZERO,
             "balance": _decimal(d.get("balance")) or ZERO, "source": "declared"}
            for d in declared_debts
        ]
    )  # fmt: skip
    notes = await notes_of(session, case.id)
    debts: list[dict[str, Any]] = []
    for number, debt in enumerate(listed, 1):
        key = f"debt:{debt['source']}:{number}"
        note = notes.get((FileNoteKind.PAID_OFF.value, key))
        # A mark made for a different figure does not carry over to this one.
        marked = (
            note is not None
            and note.applies
            and note.subject == debt["label"]
            and note.balance == debt["balance"]
            and note.monthly_payment == debt["monthly_payment"]
        )
        debts.append(
            {**debt, "key": key, "paid_off": marked, "note": note.note if marked and note else None}
        )
    consolidating = application.purpose == "debt_consolidation"
    paid_off = [i for i, d in enumerate(debts) if d["paid_off"]] if consolidating else []
    declared_gone: set[int] = set()
    for index in paid_off:
        if record is None:
            declared_gone.add(index)
            continue
        same = next(
            (
                i
                for i, d in enumerate(declared_debts)
                if i not in declared_gone
                and d.get("kind") == debts[index]["kind"]
                and _decimal(d.get("balance")) == debts[index]["balance"]
            ),
            None,
        )
        if same is not None:
            declared_gone.add(same)
    declared_left = _declared_totals(
        [d for i, d in enumerate(declared_debts) if i not in declared_gone]
    )
    bureau_left = _bureau_totals([d for i, d in enumerate(bureau_debts) if i not in paid_off])

    exposure_check = latest_check.get(CheckKind.EXISTING_EXPOSURE)
    bank_exposure = (exposure_check.amount if exposure_check else None) or ZERO
    # The higher of what was declared and what the bureau shows.
    payments = max(declared_payments, bureau_payments)
    unsecured = max(declared_unsecured, bureau_unsecured, bank_exposure)

    amount, term, _ = await current_terms(session, case.id, application)
    inputs = Inputs(
        reference_date=reference,
        amount=amount,
        term_months=term,
        purpose=application.purpose,
        date_of_birth=_date(answers.get("date_of_birth")),
        resident=answers.get("resident"),
        employment_type=answers.get("employment_type"),
        months_employed=months,
        household_size=answers.get("household_size"),
        gross_income=gross,
        variable_income=variable,
        other_income=proven_other,
        net_income=net,
        housing_cost=_decimal(answers.get("housing_cost")),
        living_costs=_decimal(answers.get("living_costs")) or ZERO,
        debt_payments=payments,
        unsecured_balance=unsecured,
        credit_score=record.score if record else None,
        worst_days_past_due=record.worst_days_past_due if record else None,
        politically_exposed=bool(answers.get("politically_exposed")),
        missing=tuple(missing),
        checks=tuple(sorted((c.kind.value, c.result.value) for c in latest_check.values())),
        settled_payments=payments - max(declared_left[0], bureau_left[0]),
        settled_balance=sum((debts[i]["balance"] for i in paid_off), ZERO),
        settled_unsecured=unsecured - max(declared_left[1], bureau_left[1], bank_exposure),
        document_dates=tuple(
            (kind, None if (dated := newest_date(read[kind], names)) is None else dated.isoformat())
            for kind, names in DATED.items()
            if read.get(kind)
        ),
        id_expires_on=newest_date(identity, ("expiry_date",)),
        passport_undated=bool(read.get("passport"))
        and not read.get("national_id")
        and newest_date(read["passport"], ("expiry_date",)) is None,
    )

    first = identity[-1] if identity else None
    comparisons = [
        _compare(
            "name",
            "Name",
            answers.get("full_name"),
            first.value("full_name") if first else None,
            [first.evidence("full_name")] if first else [],
        ),
    ]
    born = _date(first.value("date_of_birth")) if first else None
    comparisons.append(
        _compare(
            "date_of_birth",
            "Date of birth",
            inputs.date_of_birth,
            born,
            [first.evidence("date_of_birth")] if first else [],
            same=born == inputs.date_of_birth,
        )
    )
    address = proof[-1] if proof else None
    comparisons.append(
        _compare(
            "address",
            "Address",
            answers.get("address"),
            address.value("address") if address else None,
            [address.evidence("address")] if address else [],
        )
    )
    comparisons.append(
        _compare(
            "employer",
            "Employer",
            answers.get("employer_name"),
            letter.value("employer_name") if letter else None,
            [letter.evidence("employer_name")] if letter else [],
        )
    )
    declared_gross = _decimal(answers.get("monthly_gross_income"))
    close = None
    if declared_gross and gross is not None:
        total = gross + variable
        tolerance = get_portal_config().income_difference_review
        close = abs(declared_gross - total) <= declared_gross * tolerance
    comparisons.append(
        _compare(
            "income",
            "Gross monthly income (payslips)",
            declared_gross,
            None if gross is None else gross + variable,
            pay_evidence,
            same=close,
        )
    )
    comparisons.append(
        _compare(
            "debts",
            "Monthly debt payments (credit report)",
            declared_payments,
            bureau_payments if record else None,
            sources.get("credit_score", []),
            same=record is not None and bureau_payments <= declared_payments,
        )
    )
    statements = read.get("bank_statement", [])
    for key, label, documents_of_kind, name in (
        ("payslip_name", "Name on the payslip", read.get("pay_stub", []), "employee_name"),
        ("letter_name", "Name on the job letter", letters, "employee_name"),
        ("statement_name", "Name on the bank statement", statements, "account_holder"),
    ):
        other = next(
            (
                d
                for d in documents_of_kind
                if d.value(name)
                and not _same_text(str(answers.get("full_name") or ""), str(d.value(name)))
            ),
            documents_of_kind[-1] if documents_of_kind else None,
        )  # one wrong name among several is enough to show
        comparisons.append(
            _compare(
                key,
                label,
                answers.get("full_name"),
                other.value(name) if other else None,
                [other.evidence(name)] if other else [],
            )
        )
    tolerance = get_portal_config().income_difference_review
    comparisons.append(_salary_seen(slips, statements, tolerance))
    if declared_other:
        comparisons.append(
            {
                "key": "other_income",
                "label": "Other income (counted only with recorded proof)",
                "declared": f"{declared_other:,.2f}",
                "documented": f"{proven_other:,.2f}",
                "status": "matches" if proven_other == declared_other else "not_available",
                "evidence": [],
            }
        )
    return FileFacts(
        debts=debts,
        inputs=inputs,
        answers=answers,
        comparisons=comparisons,
        sources=sources,
        documents_pending=sum(
            d.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING) for d in documents
        ),
        documents_failed=sum(d.status == DocumentStatus.FAILED for d in documents),
    )
