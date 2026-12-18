"""The code check on the personal loan memo: nothing is called verified before a person has
recorded the check behind it. The check reads the draft only; no model is involved."""

from __future__ import annotations

import pytest

from app.agents.common.draft import code_checks
from app.agents.common.guardrails import strip
from app.agents.config import get_agents_config
from app.agents.personal_banking.wording import MemoWording
from app.llm.prompts import load_prompt

PENDING = MemoWording(pending=frozenset({"employer", "existing_exposure", "sanctions_aml"}))


@pytest.mark.parametrize(
    "sentence",
    [
        "Declared income of BBD 4,200.00 is verified and recent.",
        "Identity, income and employment have been verified and match declared details.",
        "Gross income is corroborated across payslip, employer records and bank statement.",
        "All personal details, income and existing debts are confirmed.",
        "The employer check is not recorded, so income is verified only by the payslip.",
    ],
)
def test_a_claim_of_verification_fails_while_a_check_is_open(sentence: str) -> None:
    assert PENDING.fails(sentence)


@pytest.mark.parametrize(
    "sentence",
    [
        "Income has not yet been verified.",
        "Existing exposure has not been independently verified.",
        "Direct employer verification must be confirmed before the file goes further.",
        "Employment is still to be verified.",
        "The limit is six times verified net monthly income.",
        "Take-home pay of BBD 3,900.00 was confirmed in the bank account.",
        "Has the source of funds been verified?",
        "The employer verification check has not been recorded.",
        "The payslip shows gross monthly income of BBD 5,000.00.",
    ],
)
def test_wording_that_claims_nothing_passes(sentence: str) -> None:
    assert not PENDING.fails(sentence)


def test_nothing_fails_once_the_employer_and_exposure_checks_are_recorded() -> None:
    recorded = MemoWording(pending=frozenset({"sanctions_aml"}))

    assert not recorded.fails("Income and existing debts are verified.")


def test_only_the_statements_are_checked_and_the_failing_ones_are_removed() -> None:
    draft = {
        "summary": "A loan was asked for. Income is verified.",
        "strengths": ["Debts are confirmed.", "Credit score of 735 is within policy."],
        "points_to_review": [],
        "questions": ["Can the employer confirm that income was verified"],
        "conditions": [{"text": "Record the check once income is verified."}],
    }

    issues = PENDING.issues(draft)
    final, removed = strip(draft, issues, PENDING.fails)

    assert [i["where"] for i in issues] == ["summary", "strengths[0]"]
    assert "say what the document shows" in issues[0]["problem"]
    assert final["summary"] == "A loan was asked for."
    assert final["strengths"] == ["Credit score of 735 is within policy."]
    assert final["questions"] == draft["questions"]
    assert [r["where"] for r in removed] == ["summary", "strengths[0]"]


def test_the_memo_spec_checks_the_wording_against_the_open_checks() -> None:
    from app.agents.personal_banking.run import spec_for
    from tests.agents.test_pl_agents import make_case

    case = make_case()  # its findings include the unrecorded employer check
    spec = spec_for(case.dossier, case.findings, None)
    empty = {"strengths": [], "points_to_review": [], "questions": [], "conditions": []}

    issues = code_checks(spec, {"summary": "Income is verified.", **empty}, get_agents_config())

    assert spec.prompt_id == "pl-writer@3"
    assert [i["kind"] for i in issues] == ["unrecorded check"]


def test_the_writer_is_told_how_to_word_what_the_checks_found() -> None:
    writer = " ".join((load_prompt("pl-writer@3").system or "").split())

    assert "every rule result that is not within policy" in writer
    assert 'do not write "verified", "confirmed" or "corroborated"' in writer
    assert "unless a rule line in <dossier> says so" in writer
    assert "The bank statement shows take-home pay, not gross pay" in writer
    assert 'written "Record the ... check"' in writer


def test_the_writer_is_told_to_say_in_the_summary_when_no_loan_fits() -> None:
    writer = " ".join((load_prompt("pl-writer@3").system or "").split())

    assert 'a what-if scenario about "the smallest loan the policy allows"' in writer
    assert "no choice of amount or term changes that" in writer
    assert "Any other what-if scenario is not the file's result" in writer
