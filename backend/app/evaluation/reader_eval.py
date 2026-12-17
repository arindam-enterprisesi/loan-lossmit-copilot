"""How well a reader reads the made-up documents (docs/d1-reader-plan.md).

    uv run python -m app.evaluation.reader_eval                   # d1
    uv run python -m app.evaluation.reader_eval --reader claude   # the same, with Claude

It runs the pipeline's own reader classes over every synthetic document, read into numbered lines
the way ingestion does it, and compares the values with the scenario they were made from. Real
calls: d1 costs a fraction of a cent for the set, Claude about 25 cents. Only made-up documents
are read from disk, so nothing else can be sent.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.llm.env import load_provider_env
from app.llm.reader import load_reader_config
from app.services.classification import Classification, Classifier, LlmClassifier
from app.services.d1_reader import D1Classifier, D1Extractor
from app.services.doc_lines import DocLine
from app.services.document_config import DocumentFieldsConfig, get_document_fields
from app.services.extractor import ExtractionOutcome, Extractor, LlmExtractor
from app.services.ingestion import ParsedLine, add_layout, parse_file
from app.services.ingestion_config import get_ingestion_config
from app.services.normalize import parse_amount, parse_date
from app.services.ocr import default_ocr

DATA = Path(__file__).resolve().parents[3] / "data"
ROOT = DATA / "synthetic" / "rendered"
BARBADOS_DAY = date(2026, 12, 1)  # the applicants' documents are dated back from this day

Row = dict[str, Any]


@dataclass(frozen=True)
class Document:
    name: str
    doc_type: str
    data: bytes
    values: Row  # field name -> correct value; None: not on the page
    rows: dict[str, list[Row]]  # list name -> correct rows
    day_first: bool = False


# --- the correct answers ----------------------------------------------------------------------


def _scenario_values(doc_type: str, f: Row) -> Row:
    if doc_type == "pay_stub":
        return {
            "employer_name": f["employer"]["name"],
            "employee_name": f["employee"],
            "pay_frequency": f.get("pay_frequency"),
            "pay_period_start": f.get("period_start"),
            "pay_period_end": f.get("period_end"),
            "pay_date": f.get("pay_date"),
            "gross_pay_current": f.get("gross_current"),
            "total_deductions_current": f.get("deductions_current"),
            "net_pay_current": f.get("printed_net_current") or f.get("net_current"),
            "gross_pay_ytd": f.get("gross_ytd"),
            "total_deductions_ytd": f.get("deductions_ytd"),
            "net_pay_ytd": f.get("net_ytd"),
        }
    if doc_type == "w2":
        boxes = (
            "box1_wages:box1 box2_federal_tax_withheld:box2 box3_social_security_wages:box3 "
            "box4_social_security_tax:box4 box5_medicare_wages:box5 box6_medicare_tax:box6"
        )
        return {
            "tax_year": str(f["tax_year"]),
            "employer_name": f["employer"]["name"],
            "employee_name": f["employee"],
            **{name: f.get(key) for name, key in (b.split(":") for b in boxes.split())},
        }
    if doc_type == "tax_return_1040":
        return {
            "tax_year": str(f["tax_year"]),
            "taxpayer_names": f["taxpayer"],
            "filing_status": f.get("filing_status"),
            "wages": f.get("wages"),
            "total_income": f.get("total_income"),
            "adjusted_gross_income": f.get("adjusted_gross_income"),
        }
    if doc_type == "bank_statement":
        amounts = [Decimal(t["amount"]) for t in f.get("transactions", [])]
        return {
            "institution_name": f["bank"],
            "account_holder": f["account_holder"],
            "account_last4": f["account_last4"],
            "statement_period_start": f["period_start"],
            "statement_period_end": f["period_end"],
            "opening_balance": f["opening_balance"],
            "closing_balance": f["closing_balance"],
            "total_deposits": str(sum((a for a in amounts if a > 0), Decimal(0))),
            "total_withdrawals": str(-sum((a for a in amounts if a < 0), Decimal(0))),
        }
    if doc_type == "mortgage_statement":
        keys = {
            "servicer": "servicer",
            "borrower_names": "borrower",
            "loan_number": "loan_number",
            "statement_date": "statement_date",
            "payment_due_date": "payment_due_date",
            "unpaid_principal_balance": "unpaid_principal_balance",
            "interest_rate": "interest_rate_pct",
            "principal_and_interest": "principal_and_interest",
            "escrow": "escrow",
            "regular_monthly_payment": "monthly_payment",
            "past_due_amount": "past_due_amount",
            "fees": "late_fees",
            "total_amount_due": "total_due",
        }
        return {name: f[key] for name, key in keys.items()}
    if doc_type == "mortgage_assistance_application":
        return {
            "borrower_names": f["borrower"],
            "loan_number": f["loan_number"],
            "property_address": f["property_address"],
            "occupancy": f["occupancy"],
            "intent": f["intent"],
            "total_monthly_expenses": f["total_expenses"],
            "signed_date": f["signed_date"],
        }
    if doc_type == "credit_report":
        return {"consumer_name": f["consumer"], "report_date": f["report_date"]}
    if doc_type == "hardship_letter":
        return {"borrower_name": f["lines"][0]}
    return {}


def _scenario_rows(doc_type: str, f: Row, printed: Sequence[str]) -> dict[str, list[Row]]:
    if doc_type == "pay_stub":
        return {"earnings": f["earnings"], "deductions": f["deductions"]}
    if doc_type == "w2":
        return {"box12": f["box12"]}
    if doc_type == "bank_statement":
        balance, rows = Decimal(f["opening_balance"]), []
        for t in f["transactions"]:
            balance += Decimal(t["amount"])
            if any(t["date"] in line and t["description"] in line for line in printed):
                rows.append({**{k: t[k] for k in ("date", "description", "amount")}})
                rows[-1]["balance"] = str(balance)
        return {"transactions": rows}
    if doc_type == "credit_report":
        return {
            "scores": [{"bureau": s["bureau"], "value": s["score"]} for s in f["scores"]],
            "tradelines": f["tradelines"],
            "inquiries": f["inquiries"],
        }
    if doc_type == "mortgage_assistance_application":
        return {
            "hardship_reasons": [
                {"reason": r["reason"]} for r in f["hardship_reasons"] if r["checked"]
            ],
            "monthly_income": [
                {"description": "Gross monthly income", "amount": f["monthly_gross_income"]},
                {"description": "Other income", "amount": f["other_income"]},
            ],
            "monthly_expenses": [
                {"description": e["category"], "amount": e["amount"]} for e in f["expenses"]
            ],
            "assets": f["assets"],
        }
    return {}


def _scenario_documents() -> list[Document]:
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    facts = {}
    for path in (DATA / "synthetic" / "scenarios").glob("*.json"):
        for doc in json.loads(path.read_text(encoding="utf-8"))["documents"]:
            facts[path.stem, doc["id"]] = doc["facts"]
    documents = []
    for item in manifest["files"]:
        if item["path"].startswith("broken") or not item.get("doc_type"):
            continue
        data = (ROOT / item["path"]).read_bytes()
        doc_type = item["doc_type"]
        f = facts[item["borrower"], item["document_id"]]
        printed = [line.text for line in read_lines(data)]
        documents.append(
            Document(
                item["path"],
                doc_type,
                data,
                _scenario_values(doc_type, f),
                _scenario_rows(doc_type, f, printed),
            )
        )
    return documents


def _barbados_documents() -> list[Document]:
    """Another country's layouts: job letter, ID, proof of address, a payslip and a statement."""
    sys.path.insert(0, str(DATA))
    barbados: Any = importlib.import_module("synthetic.barbados")  # lives in data/, not in app

    day = BARBADOS_DAY
    paid = day - timedelta(days=7)
    found = []
    for a in barbados.APPLICANTS:
        files = barbados.documents(a, as_of=day)
        deductions = a.gross - a.net
        rent, spend, opening = Decimal(a.housing), Decimal("850.00"), Decimal("2100.00")
        statement = [
            (paid - timedelta(days=3), f"PAYROLL {a.employer.upper()}", a.net),
            (paid - timedelta(days=2), "RENT", -rent),
            (paid - timedelta(days=1), "GROCERIES AND UTILITIES", -spend),
        ]
        balance, rows = opening, []
        for when, what, amount in statement:
            balance += amount
            rows.append(
                {
                    "date": when.isoformat(),
                    "description": what,
                    "amount": str(amount),
                    "balance": str(balance),
                }
            )
        answers = {
            "job_letter.pdf": (
                "job_letter",
                {
                    "employer_name": a.employer,
                    "employee_name": a.name,
                    "position": a.position,
                    "employment_start_date": a.started_iso,
                    "employment_status": "Permanent",
                    "monthly_salary": str(a.gross),
                    "letter_date": (day - timedelta(days=17)).isoformat(),
                },
                {},
            ),
            "national_id.pdf": (
                "national_id",
                {
                    "full_name": a.name,
                    "date_of_birth": a.born_iso,
                    "id_number": a.id_number.replace("-", "")[-4:],
                    "expiry_date": "2031-12-31",
                },
                {},
            ),
            "proof_of_address.pdf": (
                "proof_of_address",
                {
                    "full_name": a.name,
                    "address": a.address,
                    "issuer": "Island Light and Power",
                    "issue_date": (day - timedelta(days=22)).isoformat(),
                },
                {},
            ),
            "payslip.pdf": (
                "pay_stub",
                {
                    "employer_name": a.employer,
                    "employee_name": a.name,
                    "pay_frequency": "Monthly",
                    "pay_period_start": (paid - timedelta(days=29)).isoformat(),
                    "pay_period_end": paid.isoformat(),
                    "pay_date": paid.isoformat(),
                    "gross_pay_current": str(a.gross),
                    "total_deductions_current": str(deductions),
                    "net_pay_current": str(a.net),
                    "gross_pay_ytd": str(a.gross * 11),
                    "total_deductions_ytd": str(deductions * 11),
                },
                {
                    "earnings": [
                        {
                            "description": "Regular",
                            "current": str(a.gross),
                            "ytd": str(a.gross * 11),
                        }
                    ],
                    "deductions": [],
                },
            ),
            "bank_statement.pdf": (
                "bank_statement",
                {
                    "institution_name": "Caribbean Mutual Bank",
                    "account_holder": a.name,
                    "account_last4": "4821",
                    "statement_period_start": (paid - timedelta(days=29)).isoformat(),
                    "statement_period_end": paid.isoformat(),
                    "opening_balance": str(opening),
                    "closing_balance": str(balance),
                    "total_deposits": str(a.net),
                    "total_withdrawals": str(rent + spend),
                },
                {"transactions": rows},
            ),
        }
        for name, (doc_type, values, table) in answers.items():
            found.append(
                Document(f"barbados/{a.slug}/{name}", doc_type, files[name], values, table, True)
            )
    return found


# --- reading and scoring ----------------------------------------------------------------------


def read_lines(data: bytes) -> list[DocLine]:
    """A PDF as numbered lines, read the way ingestion reads it (Tesseract for a picture page)."""
    config = get_ingestion_config()
    lines: list[DocLine] = []
    for page in parse_file(data, "application/pdf", config.render_dpi).pages:
        if sum(len(line.text) for line in page.lines) < config.ocr.min_text_chars:
            ocr = default_ocr(config, "tesseract")
            read = ocr.read_page(page.png, page.width, page.height)
            page.lines = [ParsedLine(o.text, o.bbox, o.confidence, o.words) for o in read]
        add_layout(page, config.tables)
        lines += [
            DocLine(page.page_no, number, line.text, line.layout)
            for number, line in enumerate(page.lines, start=1)
        ]
    return lines


def _words(value: Any) -> str:
    """Lower case, with punctuation and extra spaces gone."""
    return " ".join("".join(c if c.isalnum() else " " for c in str(value)).lower().split())


def same(kind: str, expected: Any, got: str | None, *, day_first: bool = False) -> bool:
    """Is what was read the correct value? Empty must be read as empty."""
    nothing = {"", "none", "n a", "null"}
    if expected is None or _words(expected) in nothing:
        return got is None or _words(got) in nothing
    if got is None:
        return False
    if kind == "date":
        parsed = parse_date(got, day_first=day_first) or parse_date(got)
        return parsed is not None and parsed.isoformat() == str(expected)
    if kind == "amount":
        amount = parse_amount(got)
        return amount is not None and amount == Decimal(str(expected))
    if kind == "number":
        try:
            return Decimal(got.replace(",", "").replace("%", "").strip()) == Decimal(str(expected))
        except InvalidOperation:
            return False
    if kind == "id_last4":
        return "".join(c for c in got if c.isdigit())[-4:] == str(expected)
    return _words(got) == _words(expected)


def signed(value: str, sign: str | None) -> str:
    return f"-{value}" if sign == "-" and not value.startswith("-") else value


def table_rows(outcome: ExtractionOutcome, prefix: str) -> list[dict[str, str]]:
    rows: dict[int, dict[str, str]] = defaultdict(dict)
    for name, field in outcome.fields.items():
        number, _, part = name.removeprefix(prefix).partition("_")
        if name.startswith(prefix) and number.isdigit() and field.value is not None:
            rows[int(number)][part] = signed(field.value, field.sign)
    return [rows[n] for n in sorted(rows)]


def score_rows(
    expected: Sequence[Row],
    got: Sequence[dict[str, str]],
    kinds: dict[str, str],
    *,
    day_first: bool,
) -> tuple[Counter[str], list[str]]:
    """Match each correct row to the read row that shares the most cells with it."""
    unused = list(got)
    counts: Counter[str] = Counter(rows=len(expected))
    misses: list[str] = []

    def right_cells(row: Row, other: dict[str, str], parts: Iterable[str]) -> list[str]:
        return [p for p in parts if same(kinds[p], row[p], other.get(p), day_first=day_first)]

    for row in expected:
        parts = [p for p in kinds if p in row and p != "column"]
        counts["cells"] += len(parts)
        best = max(unused, key=lambda other: len(right_cells(row, other, parts)), default=None)
        right = right_cells(row, best, parts) if best is not None else []
        if best is None or not right:
            misses.append(f"row not read: {row}")
            continue
        unused.remove(best)
        counts["cells_right"] += len(right)
        counts["whole"] += len(right) == len(parts)
        misses += [
            f"{p}: expected {row[p]!r}, read {best.get(p)!r}" for p in parts if p not in right
        ]
    counts["extra"] = len(unused)
    misses += [f"extra row: {row}" for row in unused]
    return counts, misses


def score(
    document: Document, outcome: ExtractionOutcome, fields: DocumentFieldsConfig
) -> tuple[Counter[str], list[str]]:
    counts: Counter[str] = Counter()
    misses: list[str] = []
    for name, expected in document.values.items():
        read = outcome.fields.get(name)
        got = signed(read.value, read.sign) if read and read.value is not None else None
        kind = fields.kind_of(document.doc_type, name)
        ok = same(kind, expected, got, day_first=document.day_first)
        counts["values"] += 1
        counts["values_right"] += ok
        if read is not None:
            counts[f"{read.certainty}_{'right' if ok else 'wrong'}"] += 1
        if not ok:
            sure = read.certainty if read else "-"
            misses.append(f"{name}: expected {expected!r}, read {got!r} ({sure})")
    specs = {row.source: row for row in fields.rows(document.doc_type)}
    for source, expected_rows in document.rows.items():
        spec = specs[source]
        prefix = spec.prefix
        table, wrong = score_rows(
            expected_rows,
            table_rows(outcome, prefix),
            dict(spec.parts),
            day_first=document.day_first,
        )
        counts += table
        misses += [f"{source} {w}" for w in wrong]
    return counts, misses


class _NoFallback:
    """In a measurement a failed d1 call must show, not be hidden by the other reader."""

    async def classify(self, lines: Sequence[DocLine]) -> Classification:
        raise RuntimeError("d1 failed")

    async def extract(self, doc_type: str, lines: Sequence[DocLine]) -> ExtractionOutcome:
        raise RuntimeError("d1 failed")


def _summary(title: str, c: Counter[str]) -> str:
    parts = [f"values {c['values_right']}/{c['values']}"]
    if c["rows"] or c["extra"]:
        parts.append(f"rows {c['whole']}/{c['rows']} (cells {c['cells_right']}/{c['cells']})")
        parts.append(f"extra rows {c['extra']}")
    return f"{title:34} {', '.join(parts)}"


async def run(reader: str, only: str | None) -> None:
    load_provider_env()
    fields = get_document_fields()
    documents = _scenario_documents() + _barbados_documents()
    if only:
        documents = [d for d in documents if d.doc_type == only]
    classifier: Classifier
    extractor: Extractor
    if reader == "d1":
        config = load_reader_config()
        every = sorted({d.doc_type for d in documents if d.values or d.rows})
        classifier = D1Classifier(_NoFallback(), config=config)
        extractor = D1Extractor(_NoFallback(), config=config.model_copy(update={"types": every}))
    else:
        classifier, extractor = LlmClassifier(), LlmExtractor()

    by_type: dict[str, Counter[str]] = defaultdict(Counter)
    types: Counter[str] = Counter()
    notes: list[str] = []
    for document in documents:
        lines = read_lines(document.data)
        chosen = await classifier.classify(lines)
        applied = chosen.certainty == "high"
        types["documents"] += 1
        types["right"] += chosen.doc_type == document.doc_type
        types["wrong_and_applied"] += applied and chosen.doc_type != document.doc_type
        types["to_a_person"] += not applied
        if chosen.doc_type != document.doc_type or not applied:
            notes.append(f"{document.name}: type read as {chosen.doc_type} ({chosen.certainty})")
        if not (document.values or document.rows):
            continue
        outcome = await extractor.extract(document.doc_type, lines)
        counts, misses = score(document, outcome, fields)
        by_type[document.doc_type] += counts
        notes += [f"{document.name}: {m}" for m in [*misses, *outcome.signals]]

    print(f"reader: {reader}\n")
    total: Counter[str] = Counter()
    for doc_type, counts in sorted(by_type.items()):
        total += counts
        print(_summary(doc_type, counts))
    print(_summary("ALL", total))
    print(
        f"type: {types['right']}/{types['documents']} right, {types['to_a_person']} left to a "
        f"person, {types['wrong_and_applied']} wrong and applied"
    )
    for level in ("high", "medium", "low"):
        right, wrong = total[f"{level}_right"], total[f"{level}_wrong"]
        print(f"single values marked {level}: {right} right, {wrong} wrong")
    if isinstance(classifier, D1Classifier) and isinstance(extractor, D1Extractor):
        tokens = classifier.input_tokens + extractor.input_tokens
        price = load_reader_config().price_per_million_input_tokens
        print(f"input tokens {tokens}, cost ${price * tokens / 1_000_000:.6f}")
    print("\n" + "\n".join(notes))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reader", choices=("d1", "claude"), default="d1")
    parser.add_argument("--only", help="one document type, for example pay_stub")
    args = parser.parse_args()
    asyncio.run(run(args.reader, args.only))


if __name__ == "__main__":
    main()
