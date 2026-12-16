"""The text behind each clause a personal loan rule cites."""

import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pypdfium2
import pytest

from app.db.enums import CheckKind, CheckResult
from app.services import credit_policy
from app.services.credit_policy import get_pack, load_clauses, passages_for
from app.services.personal_loan import Inputs, evaluate

DOCS = Path(__file__).resolve().parents[3] / "docs"
PDF = DOCS / "CIBC_Caribbean_Retail_Credit_Policy_(Copilot).pdf"


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _policy_text() -> str:
    document = pypdfium2.PdfDocument(PDF)
    return _flat(" ".join(page.get_textpage().get_text_range() for page in document))


def test_every_quoted_line_is_in_the_policy_word_for_word() -> None:
    text = _policy_text()
    for clause in load_clauses().clauses:
        for line in clause.lines:
            assert _flat(line) in text, (clause.ref, line)


def _every_rule_fired() -> set[str]:
    """Inputs that make each rule appear, so each cited clause is seen."""
    stretched = Inputs(
        reference_date=date(2026, 12, 7),
        amount=Decimal(20000),
        term_months=60,
        purpose="debt_consolidation",
        date_of_birth=date(1962, 1, 1),
        resident=False,
        employment_type="probation",
        months_employed=3,
        household_size=2,
        gross_income=Decimal(5000),
        net_income=Decimal(3900),
        housing_cost=Decimal(1000),
        debt_payments=Decimal(400),
        credit_score=580,
        worst_days_past_due=90,
        politically_exposed=True,
        rate_type="variable",
        missing=("A payslip",),
        checks=(
            (CheckKind.SANCTIONS_AML, CheckResult.ISSUE_FOUND),
            (CheckKind.EMPLOYER, CheckResult.ISSUE_FOUND),
        ),
    )
    empty = Inputs(reference_date=date(2026, 12, 7))
    return {r.clause for inputs in (stretched, empty) for r in evaluate(get_pack(), inputs).results}


def test_every_clause_a_rule_cites_has_text_behind_it() -> None:
    cited = _every_rule_fired() - {"completeness"}
    assert cited
    for clause in cited:
        found = passages_for(clause)
        assert found, clause
        assert all(p["lines"] or p["withheld"] for p in found), clause
        wanted = {part.strip().removeprefix("v0.9 ") for part in clause.split(",")}
        assert {p["ref"].removeprefix("v0.9 ") for p in found} == wanted, clause


def test_policy_text_is_marked_as_a_quote_and_addendum_text_is_not() -> None:
    quoted, addendum = passages_for("v0.9 s9.3, BB-03")
    assert quoted["quoted"] is True
    assert "v0.9" in quoted["source"]
    assert addendum["quoted"] is False
    assert "illustrative" in addendum["source"]
    assert any("30000" in line for line in addendum["lines"])


def test_lines_with_decision_wording_are_counted_but_not_shown() -> None:
    (target,) = passages_for("v0.9 s9.3")
    assert target["withheld"] == 1
    assert len(target["lines"]) == 2
    shown = [line for c in _every_rule_fired() for p in passages_for(c) for line in p["lines"]]
    assert not [line for line in shown if re.search(r"approv|eligib|qualif|\boffer", line, re.I)]


def test_an_unconfirmed_value_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    pack = get_pack()
    parameters = tuple(
        p.model_copy(update={"status": "unconfirmed"}) if p.id == "BB-22" else p
        for p in pack.parameters
    )
    monkeypatch.setattr(credit_policy, "get_pack", lambda: replace(pack, parameters=parameters))
    (only,) = passages_for("BB-22")
    assert "unconfirmed" in only["lines"][0]


def test_completeness_is_not_a_policy_clause() -> None:
    assert passages_for("completeness") == []


def test_screening_cites_the_sanctions_section() -> None:
    assert "v0.9 s19" in _every_rule_fired()
