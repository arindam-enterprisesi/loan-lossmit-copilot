"""The d1 readers against a stand-in decision model. No network, no model."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import httpx
import pytest

from app.llm.reader import ReaderConfig, load_reader_config
from app.services.classification import Classification, decide_type, get_classifier
from app.services.d1_reader import D1Classifier, D1Extractor, as_printed
from app.services.doc_lines import DocLine
from app.services.extractor import ExtractionOutcome, get_extractor
from app.settings import get_settings

CONFIG: ReaderConfig = load_reader_config().model_copy(update={"key_env": None})
ABSENT = {"text": None, "span": None, "found": 0.02, "confidence": 0.0}


def lines(*pages: Sequence[str]) -> list[DocLine]:
    """Pages of rows; "|" marks table columns, as ingestion lays them out."""
    return [
        DocLine(p, n, " ".join(c.strip() for c in row.split("|")), row if "|" in row else None)
        for p, page in enumerate(pages, start=1)
        for n, row in enumerate(page, start=1)
    ]


class FakeD1:
    """Answers each question with the parts it is told to point at, where the page has them."""

    def __init__(
        self,
        values: dict[str, tuple[str, str]] | None = None,
        columns: dict[str, list[tuple[str, str]]] | None = None,
        *,
        scores: dict[str, tuple[float, float]] | None = None,
        probabilities: dict[str, float] | None = None,
        missing: float = 0.0,
        status: int = 200,
    ) -> None:
        self.values = values or {}  # question -> (the line, the part of it)
        self.columns = columns or {}
        self.scores = scores or {}
        self.probabilities = probabilities or {}
        self.missing = missing
        self.status = status
        self.asked: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.asked.append(body)
        if self.status != 200:
            return httpx.Response(self.status)
        state = body["state"]
        answers = {n: self._answer(n, q, state) for n, q in body["questions"].items()}
        return httpx.Response(200, json={"answers": answers, "usage": {"input_tokens": 10}})

    def _answer(self, name: str, question: dict[str, Any], state: str) -> dict[str, Any]:
        if question["type"] == "noul":
            return {"noul": self.missing}
        if question["type"] == "choice":
            return {"probabilities": self.probabilities}
        if question["type"] == "spans":
            return {
                "spans": [
                    self._at(state, line, part, 0.99, None)
                    for line, part in self.columns.get(name, [])
                    if line in state
                ]
            }
        line, part = self.values.get(name, ("\0", ""))
        if line not in state:
            return dict(ABSENT)
        return self._at(state, line, part, *self.scores.get(name, (0.99, 0.99)))

    @staticmethod
    def _at(state: str, line: str, part: str, found: float, confidence: float | None) -> Any:
        begin = state.index(line) + line.index(part)
        answer = {"text": part, "span": [begin, begin + len(part)], "found": found}
        return answer if confidence is None else answer | {"confidence": confidence}


class Fallback:
    def __init__(self) -> None:
        self.calls = 0

    async def classify(self, lines: Sequence[DocLine]) -> Classification:
        self.calls += 1
        return Classification("w2", "high", [], [], "claude", "haiku")

    async def extract(self, doc_type: str, lines: Sequence[DocLine]) -> ExtractionOutcome:
        self.calls += 1
        return ExtractionOutcome({}, [], provider="claude", model="haiku")


def extractor(fake: FakeD1, fallback: Fallback) -> D1Extractor:
    return D1Extractor(fallback, config=CONFIG, transport=httpx.MockTransport(fake), wait=0)


def classifier(fake: FakeD1, fallback: Fallback) -> D1Classifier:
    return D1Classifier(fallback, config=CONFIG, transport=httpx.MockTransport(fake), wait=0)


# --- pay stub: totals, a summary page, amounts by column --------------------------------------

EARN = "Regular | 80.00 | 34.50 | 2,760.00 | 52,440.00"
TOTAL = "Gross Pay |  |  | 2,760.00 | 52,440.00"
TAX = "401(k) deferral | 184.23 | 3,500.37"
STUB = lines(
    [
        "Employee: Daniel Reyes",
        "EARNINGS | Hours | Rate | Current | Year to date",
        EARN,
        TOTAL,
        "DEDUCTIONS | Current | Year to date",
        TAX,
        "Net Pay 2,083.61",
    ],
    ["YEAR-TO-DATE SUMMARY", "Regular, year to date 52,440.00"],
)
STUB_COLUMNS = {
    "earnings.description": [
        (EARN, "Regular"),
        (TOTAL, "Gross Pay"),
        ("Regular, year to date 52,440.00", "Regular"),
    ],
    "deductions.description": [(TAX, "401(k) deferral")],
    # d1's answer for an amount starts at the name, as it did in testing
    "deductions.current": [(TAX, "401(k) deferral | 184.23")],
}


async def test_pay_stub_rows_leave_out_totals_and_repeats_and_read_columns() -> None:
    fake = FakeD1(
        {
            "employee_name": ("Employee: Daniel Reyes", "Daniel Reyes"),
            "net_pay_current": ("Net Pay 2,083.61", "2,083.61"),
        },
        STUB_COLUMNS,
    )
    outcome = await extractor(fake, Fallback()).extract("pay_stub", STUB)

    values = {name: field.value for name, field in outcome.fields.items()}
    assert values == {
        "employee_name": "Daniel Reyes",
        "net_pay_current": "2,083.61",
        "earnings_001_description": "Regular",
        "earnings_001_hours": "80.00",
        "earnings_001_rate": "34.50",
        "earnings_001_current": "2,760.00",
        "earnings_001_ytd": "52,440.00",
        "deduction_001_description": "401(k) deferral",
        "deduction_001_current": "184.23",
        "deduction_001_ytd": "3,500.37",
    }
    assert outcome.fields["net_pay_current"].lines == ["p1-L7"]
    assert outcome.fields["earnings_001_current"].lines == ["p1-L3"]
    assert (outcome.provider, outcome.model, outcome.prompt_id) == ("liquid", "d1.3", "d1-read@1")


async def test_a_line_with_nothing_this_period_is_kept() -> None:
    holiday = "Holiday |  |  |  | 560.00"
    stub = lines(["EARNINGS | Hours | Rate | Current | Year to date", holiday])
    fake = FakeD1(columns={"earnings.description": [(holiday, "Holiday")]})
    outcome = await extractor(fake, Fallback()).extract("pay_stub", stub)
    assert {n: f.value for n, f in outcome.fields.items()} == {
        "earnings_001_description": "Holiday",
        "earnings_001_ytd": "560.00",
    }


# --- bank statement: the column an amount is in gives its sign --------------------------------


async def test_deposit_and_withdrawal_columns_give_the_sign() -> None:
    rent = "2026-09-01 | RENT | 1,425.00 |  | 5,030.13"
    pay = "2026-09-04 | PAYROLL |  | 2,033.61 | 7,063.74"
    statement = lines(["Date | Description | Withdrawals | Deposits | Balance", rent, pay])
    fake = FakeD1(columns={"transactions.date": [(rent, "2026-09-01"), (pay, "2026-09-04")]})

    outcome = await extractor(fake, Fallback()).extract("bank_statement", statement)

    fields = outcome.fields
    assert (fields["txn_001_amount"].value, fields["txn_001_amount"].sign) == ("1,425.00", "-")
    assert (fields["txn_002_amount"].value, fields["txn_002_amount"].sign) == ("2,033.61", "+")
    assert fields["txn_002_column"].value == "Deposits"
    assert fields["txn_002_balance"].value == "7,063.74"


# --- certainty, signals, text clean-up ---------------------------------------------------------


@pytest.mark.parametrize(
    ("scores", "certainty"),
    [((0.99, 0.95), "high"), ((0.8, 0.95), "medium"), ((0.99, 0.3), "low"), ((0.6, 0.9), "low")],
)
async def test_certainty_comes_from_the_scores(scores: tuple[float, float], certainty: str) -> None:
    fake = FakeD1(
        {"tax_year": ("Form 1040 2025", "2025")}, scores={"tax_year": scores}, missing=0.9
    )
    outcome = await extractor(fake, Fallback()).extract(
        "tax_return_1040", lines(["Form 1040 2025"])
    )
    assert outcome.fields["tax_year"].certainty == certainty
    assert outcome.signals == ["Part of the document may be missing."]


@pytest.mark.parametrize(
    ("kind", "text", "value"),
    [
        ("text", "Daniel Reyes SSN XXX-XX-4821", "Daniel Reyes"),
        ("text", "[x] Reduced hours", "Reduced hours"),
        ("amount", "80.00 —", "80.00"),
        ("amount", "Gross | 3,070.50", "3,070.50"),
        ("date", "Pay date: 2026-10-02", "2026-10-02"),
        ("amount", "no figure here", None),
    ],
)
def test_as_printed_keeps_only_the_value(kind: Any, text: str, value: str | None) -> None:
    assert as_printed(kind, text) == value


# --- falling back ------------------------------------------------------------------------------


async def test_a_failed_call_is_read_by_the_fallback_after_one_retry() -> None:
    fake, fallback = FakeD1(status=503), Fallback()
    # a tax return has no tables, so one call, and its one retry
    outcome = await extractor(fake, fallback).extract("tax_return_1040", lines(["Form 1040"]))
    assert (outcome.provider, fallback.calls, len(fake.asked)) == ("claude", 1, 2)


async def test_a_type_d1_is_not_set_to_read_goes_to_the_fallback() -> None:
    fake, fallback = FakeD1(), Fallback()
    await extractor(fake, fallback).extract("credit_report", lines(["Credit report"]))
    assert (fallback.calls, fake.asked) == (1, [])


async def test_a_missing_key_uses_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_SUCH_D1_KEY", "")
    fallback = Fallback()
    config = CONFIG.model_copy(update={"key_env": "NO_SUCH_D1_KEY"})
    await D1Extractor(fallback, config=config).extract("w2", lines(["Form W-2"]))
    assert fallback.calls == 1


# --- the document type -------------------------------------------------------------------------


async def test_a_confident_type_is_applied_with_its_heading_line() -> None:
    fake = FakeD1(
        {"title": ("Form W-2 Wage and Tax Statement", "Form W-2")},
        probabilities={"w2": 0.97, "pay_stub": 0.01},
    )
    result = await classifier(fake, Fallback()).classify(
        lines(["Copy B", "Form W-2 Wage and Tax Statement"])
    )
    assert (result.doc_type, result.certainty, result.provider) == ("w2", "high", "liquid")
    assert result.justification_line_ids == ["p1-L2"]
    assert decide_type(None, result).needs_choice is False


async def test_an_unsure_type_goes_to_a_person() -> None:
    fake = FakeD1(probabilities={"proof_of_address": 0.55, "expense_bill": 0.4})
    result = await classifier(fake, Fallback()).classify(lines(["Utility bill"]))
    assert (result.doc_type, result.certainty) == ("proof_of_address", "medium")
    assert decide_type(None, result).needs_choice is True


async def test_a_failed_type_call_uses_the_fallback() -> None:
    fallback = Fallback()
    result = await classifier(FakeD1(status=401), fallback).classify(lines(["Form W-2"]))
    assert (result.provider, fallback.calls) == ("claude", 1)


# --- the setting -------------------------------------------------------------------------------


@pytest.mark.parametrize(("setting", "is_d1"), [("claude", False), ("d1", True), ("", False)])
def test_the_setting_chooses_the_reader(
    monkeypatch: pytest.MonkeyPatch, setting: str, is_d1: bool
) -> None:
    monkeypatch.setenv("DOCUMENT_READER", setting)
    get_settings.cache_clear()
    try:
        assert isinstance(get_extractor("auto"), D1Extractor) is is_d1
        assert isinstance(get_classifier("auto"), D1Classifier) is is_d1
        assert not isinstance(get_extractor("fake"), D1Extractor)
    finally:
        get_settings.cache_clear()
