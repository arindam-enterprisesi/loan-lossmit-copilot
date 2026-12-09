"""One CSV shape for synthetic and for real anonymised applications.

Only the template's columns are accepted and every value is a number, a date or one of a few
words, so a file can carry no names, no free text and nothing a model would read.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.db.enums import CheckKind, CheckResult
from app.services.credit_policy import PolicyPack
from app.services.personal_loan import Inputs
from app.services.policy_lab.records import Record
from app.services.policy_lab.settings import LabSettings, get_settings

COLUMNS = (
    "reference",
    "application_date",
    "amount",
    "term_months",
    "purpose",
    "date_of_birth",
    "resident",
    "employment_type",
    "months_employed",
    "household_size",
    "gross_income",
    "variable_income",
    "other_income",
    "net_income",
    "housing_cost",
    "living_costs",
    "debt_payments",
    "unsecured_balance",
    "credit_score",
    "worst_days_past_due",
    "politically_exposed",
    "rate_type",
    "identity_check",
    "fraud_check",
    "sanctions_check",
    "employer_check",
    "existing_borrowing_check",
    "recorded_outcome",
    "booked",
    "booked_amount",
    "booked_term_months",
    "months_on_book",
    "worst_days_past_due_12m",
    "loss_amount",
)
REQUIRED = (
    "reference",
    "application_date",
    "amount",
    "term_months",
    "date_of_birth",
    "employment_type",
    "household_size",
    "gross_income",
    "net_income",
    "debt_payments",
)
PERSONAL = re.compile(
    r"name|surname|national|passport|nrn|tin$|id_number|address|email|phone|mobile|account|iban",
    re.I,
)
REPAYMENT = ("months_on_book", "worst_days_past_due_12m", "loss_amount")
EMPLOYMENT = ("permanent", "temporary", "probation", "self_employed", "retired")
REFERENCE = re.compile(r"[A-Za-z0-9._-]{1,64}")
PURPOSE = re.compile(r"[a-z_]{1,40}")
CHECK_COLUMNS = (
    ("sanctions_check", CheckKind.SANCTIONS_AML),
    ("employer_check", CheckKind.EMPLOYER),
    ("existing_borrowing_check", CheckKind.EXISTING_EXPOSURE),
)
MAX_MONEY = Decimal(100_000_000)


class FileRefused(ValueError):
    pass


class _Row:
    def __init__(self, raw: dict[str, str]) -> None:
        self.raw = raw
        self.errors: list[str] = []

    def text(self, column: str) -> str:
        return (self.raw.get(column) or "").strip()

    def money(self, column: str) -> Decimal | None:
        value = self.text(column)
        if not value:
            return None
        try:
            number = Decimal(value)
        except InvalidOperation:
            self.errors.append(f"{column} is not a number")
            return None
        if not number.is_finite() or number < 0 or number > MAX_MONEY:
            self.errors.append(f"{column} is not a possible amount")
            return None
        return number

    def whole(self, column: str, low: int = 0, high: int = 100_000) -> int | None:
        value = self.text(column)
        if not value:
            return None
        if not re.fullmatch(r"\d{1,6}", value) or not low <= int(value) <= high:
            self.errors.append(f"{column} is not a whole number from {low} to {high}")
            return None
        return int(value)

    def day(self, column: str) -> date | None:
        value = self.text(column)
        if not value:
            return None
        try:
            found = date.fromisoformat(value)
        except ValueError:
            self.errors.append(f"{column} is not a date written as YYYY-MM-DD")
            return None
        if not 1900 <= found.year <= 2100:
            self.errors.append(f"{column} is not a possible date")
            return None
        return found

    def word(self, column: str, allowed: tuple[str, ...]) -> str | None:
        value = self.text(column).lower()
        if not value:
            return None
        if value not in allowed:
            self.errors.append(f"{column} must be one of: {', '.join(allowed)}")
            return None
        return value

    def flag(self, column: str) -> bool | None:
        value = self.word(column, ("yes", "no"))
        return None if value is None else value == "yes"


def _parse_row(
    raw: dict[str, str], pack: PolicyPack, settings: LabSettings
) -> tuple[Record | None, str, date | None, list[str], list[str]]:
    row = _Row(raw)
    warnings: list[str] = []
    reference = row.text("reference")
    if reference and not REFERENCE.fullmatch(reference):
        row.errors.append("reference must be letters, digits, dot, dash or underscore")
        reference = ""
    for column in REQUIRED:
        if not row.text(column):
            row.errors.append(f"{column} is missing")
    applied = row.day("application_date")
    born = row.day("date_of_birth")
    if applied and born and born >= applied:
        row.errors.append("date_of_birth is not before the application date")
    amount = row.money("amount")
    if amount is not None and amount <= 0:
        row.errors.append("amount must be above zero")
    gross, net = row.money("gross_income"), row.money("net_income")
    if gross is not None and net is not None and net > gross:
        row.errors.append("net_income is above gross_income")
    score = row.whole("credit_score", 0, 1000)
    if score is not None and applied is not None:
        low, high = pack.value("score_min", applied), pack.value("score_max", applied)
        if (low is not None and score < low) or (high is not None and score > high):
            row.errors.append(f"credit_score is outside the scale {low} to {high}")
    purpose = row.text("purpose").lower() or None
    if purpose and not PURPOSE.fullmatch(purpose):
        row.errors.append("purpose must be one word such as home_improvement")
    results = tuple(r.value for r in CheckResult)
    checks = tuple(
        (kind.value, result)
        for column, kind in CHECK_COLUMNS
        if (result := row.word(column, results)) is not None
    )
    outcome = row.text("recorded_outcome").lower().replace(" ", "_")
    if outcome and outcome not in settings.data.outcome_words:
        row.errors.append("recorded_outcome is not a known word")
    booked = bool(row.flag("booked"))
    if not booked and any(row.text(c) for c in REPAYMENT):
        row.errors.append("repayment figures are given for an application with no loan")
    values: dict[str, Any] = {
        "term_months": row.whole("term_months", 1, 600),
        "resident": row.flag("resident"),
        "employment_type": row.word("employment_type", EMPLOYMENT),
        "months_employed": row.whole("months_employed", 0, 1200),
        "household_size": row.whole("household_size", 1, 30),
        "housing_cost": row.money("housing_cost"),
        "debt_payments": row.money("debt_payments"),
        "worst_days_past_due": row.whole("worst_days_past_due", 0, 10_000),
        "politically_exposed": bool(row.flag("politically_exposed")),
        "rate_type": row.word("rate_type", ("fixed", "variable")) or "fixed",
    }
    for column in ("variable_income", "other_income", "living_costs", "unsecured_balance"):
        values[column] = row.money(column) or Decimal(0)
    identity = row.word("identity_check", results)
    fraud = row.word("fraud_check", results)
    booked_amount, loss = row.money("booked_amount"), row.money("loss_amount")
    booked_term = row.whole("booked_term_months", 1, 600)
    on_book = row.whole("months_on_book", 0, 1200)
    worst_12m = row.whole("worst_days_past_due_12m", 0, 10_000)
    if score is None:
        warnings.append("no credit score: handled as a thin file")
    if not row.text("housing_cost"):
        warnings.append("no housing cost: the money-left check cannot be made")
    if row.errors or applied is None:
        return None, reference, applied, row.errors, warnings
    inputs = Inputs(
        reference_date=applied,
        amount=amount,
        purpose=purpose,
        date_of_birth=born,
        gross_income=gross,
        net_income=net,
        credit_score=score,
        checks=checks,
        **values,
    )
    record = Record(
        reference=reference,
        inputs=inputs,
        identity_check=identity,
        fraud_check=fraud,
        outcome=settings.data.outcome_words.get(outcome) if outcome else None,
        booked=booked,
        booked_amount=booked_amount,
        booked_term_months=booked_term,
        months_on_book=on_book,
        worst_days_past_due_12m=worst_12m,
        loss_amount=loss,
    )
    return record, reference, applied, [], warnings


def read_csv(
    content: bytes, pack: PolicyPack, settings: LabSettings | None = None
) -> dict[str, Any]:
    """The rows and a quality report. Raises ``FileRefused`` when the file cannot be used at all."""
    settings = settings or get_settings()
    if len(content) > settings.data.max_bytes:
        raise FileRefused("The file is too large.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileRefused("The file is not UTF-8 text.") from exc
    reader = csv.DictReader(io.StringIO(text))
    header = [(h or "").strip().lower() for h in reader.fieldnames or []]
    if not header:
        raise FileRefused("The file has no header line.")
    personal = [h for h in header if h not in COLUMNS and PERSONAL.search(h)]
    if personal:
        raise FileRefused(f"Remove personal data before importing: {', '.join(personal)}.")
    unknown = [h for h in header if h not in COLUMNS]
    if unknown:
        raise FileRefused(f"These columns are not in the template: {', '.join(unknown)}.")
    absent = [c for c in REQUIRED if c not in header]
    if absent:
        raise FileRefused(f"These columns are missing: {', '.join(absent)}.")
    reader.fieldnames = header

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    filled: Counter[str] = Counter()
    issues: list[dict[str, Any]] = []
    warned = 0
    for number, raw in enumerate(reader, start=2):
        if len(rows) >= settings.data.max_rows:
            raise FileRefused(f"The file has more than {settings.data.max_rows:,} applications.")
        if None in raw:
            raise FileRefused(f"Line {number} has more values than the header.")
        filled.update(c for c in header if (raw.get(c) or "").strip())
        record, reference, applied, errors, warnings = _parse_row(raw, pack, settings)
        reference = reference or f"line-{number}"
        if reference in seen:
            errors = [*errors, "reference appears more than once"]
            record = None
        seen.add(reference)
        warned += bool(warnings)
        found = [{"level": "error", "message": m} for m in errors]
        found += [{"level": "warning", "message": m} for m in warnings]
        issues += [{"line": number, "reference": reference, **issue} for issue in found]
        rows.append(
            {
                "reference": reference,
                "application_date": applied,
                "record": record,
                "issues": found,
                "excluded": record is None,
            }
        )
    if not rows:
        raise FileRefused("The file has no applications.")

    records = [r["record"] for r in rows if r["record"] is not None]
    excluded = len(rows) - len(records)
    excluded_share = (Decimal(excluded) / len(rows)).quantize(Decimal("0.0001"))
    blocked = excluded_share > settings.data.max_excluded_share or not records
    mature = [
        r for r in records if r.booked and (r.months_on_book or 0) >= settings.risk.window_months
    ]
    dates = [r.inputs.reference_date for r in records]
    quality = {
        "rows": len(rows),
        "excluded": excluded,
        "excluded_share": str(excluded_share),
        "max_excluded_share": str(settings.data.max_excluded_share),
        "rows_with_warnings": warned,
        "completeness": {
            c: str((Decimal(filled[c]) / len(rows)).quantize(Decimal("0.0001"))) for c in header
        },
        "outcomes": dict(Counter(r.outcome or "not recorded" for r in records)),
        "from": min(dates).isoformat() if dates else None,
        "to": max(dates).isoformat() if dates else None,
        "loans": sum(1 for r in records if r.booked),
        "loans_with_history": len(mature),
        "bad_loans": sum(
            1 for r in mature if (r.worst_days_past_due_12m or 0) >= settings.risk.bad_days_past_due
        ),
        "issues": sorted(issues, key=lambda i: i["level"] != "error")[: settings.data.issues_kept],
        "issue_count": len(issues),
    }
    return {"rows": rows, "records": records, "quality": quality, "blocked": blocked}


def template() -> str:
    return ",".join(COLUMNS) + "\n"
