"""The final checks on a loss mitigation draft, in code (FR-027).

On top of the checks every report gets (figures, blocked wording, evidence), a loss mitigation
draft may not say conditions are met for an option the rules did not mark met, may not use a
what-if figure without calling it hypothetical, and may only cite passages read in this run.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from app.agents.common.draft import DraftSpec, code_checks
from app.agents.common.guardrails import strip
from app.agents.config import get_agents_config
from app.agents.loss_mitigation.checks import LmCheck
from app.agents.loss_mitigation.final_wording import CaseWording
from app.llm.checks import numbers_in
from app.prompts.schemas.reports import LmDraftV2
from app.rag.store import get_rag_store
from app.services.lm_pipeline_config import get_pipeline_config

STATUSES = {"repayment_plan": "not_met", "forbearance": "not_met", "loan_modification": "met"}
READ = "reg-x-1024-41.b"
STORED = "The surplus is -70.00 and the arrears are 5,160.00 (12 CFR 1024.41(b))."
SCENARIO_ONLY = "900.00"


def check() -> LmCheck:
    settings = get_pipeline_config().config
    return LmCheck(
        statuses=STATUSES,
        claims=settings.option_claims,
        label=settings.hypothetical_label,
        wording=CaseWording(
            change_suggestions=tuple(settings.change_suggestions),
            documented_expenses=tuple(settings.documented_expense_patterns),
            nothing_overridden=True,
        ),
        scenario_only=frozenset(numbers_in(SCENARIO_ONLY)),
        retrieved=frozenset({READ}),
        sources=frozenset(s.id for s in get_rag_store().source_info()),
        known_refs=frozenset({"hardship.surplus_stated", "checklist.bank_statements"}),
        known_findings=frozenset({"F1"}),
    )


def spec(pillar: LmCheck) -> DraftSpec:
    return DraftSpec(
        task="lm_writer",
        prompt_id="lm-writer@5",
        output_model=LmDraftV2,
        variables=lambda fixes: {},
        evidence="",
        allowed=numbers_in(STORED, SCENARIO_ONLY, READ),  # as the guidance lists its passages
        known_refs=set(pillar.known_refs),
        known_findings=set(pillar.known_findings),
        pillar=pillar,
    )


def draft(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "lender_view": "The arrears are 5,160.00.",
        "borrower_situation": "Pay fell.",
        "option_reasons": [
            {"option": "repayment_plan", "reason": "The surplus is -70.00."},
            {"option": "loan_modification", "reason": "All conditions are met."},
        ],
        "missing_information": [],
        "compliance_points": [],
        "items_for_human_review": [],
    }
    return {**base, **changes}


def found(value: dict[str, Any]) -> list[tuple[str, str]]:
    pillar = check()
    return [(i["where"], i["kind"]) for i in code_checks(spec(pillar), value, get_agents_config())]


def final(value: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    pillar = check()
    issues = code_checks(spec(pillar), value, get_agents_config())
    return strip(value, issues, pillar.fails)


def test_a_clean_draft_has_no_issue() -> None:
    clean = draft(
        compliance_points=[f"12 CFR 1024.41(b) may apply ({READ}). Check hardship.surplus_stated."],
        lender_view="In a hypothetical scenario the surplus is 900.00. The arrears are 5,160.00.",
    )
    assert found(clean) == []


def test_a_reason_claiming_an_unmet_options_conditions_is_removed_and_listed() -> None:
    value = draft(
        option_reasons=[
            {"option": "repayment_plan", "reason": "All conditions are met."},
            {"option": "loan_modification", "reason": "All conditions are met."},
        ]
    )

    assert found(value) == [("option_reasons[0].reason", "unsupported option claim")]
    kept, removed = final(value)
    assert [r["option"] for r in kept["option_reasons"]] == ["loan_modification"]
    assert removed == [
        {
            "where": "option_reasons[0]",
            "text": "All conditions are met.",
            "reason": "unsupported option claim",
        }
    ]


def test_only_the_failing_sentence_leaves_a_paragraph() -> None:
    value = draft(lender_view="The arrears are 5,160.00. The forbearance conditions are met.")

    kept, removed = final(value)

    assert kept["lender_view"] == "The arrears are 5,160.00."
    assert [r["text"] for r in removed] == ["The forbearance conditions are met."]


def test_a_what_if_figure_must_be_called_hypothetical() -> None:
    value = draft(lender_view="The surplus is 900.00. A hypothetical surplus of 900.00 differs.")

    assert found(value) == [("lender_view", "unlabelled hypothetical figure")]
    kept, _ = final(value)
    assert kept["lender_view"] == "A hypothetical surplus of 900.00 differs."


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("See reg-x-1024-41.c for the time limit.", "unresolved citation"),
        ("12 CFR 1024.41(c) may apply.", "unresolved citation"),
        ("See sample-investor-a-v1.forbearance.1.", "unresolved citation"),
        ("Check hardship.made_up before use.", "unresolved evidence"),
        ("Finding F9 is open.", "unresolved evidence"),
    ],
)
def test_a_citation_or_ref_that_does_not_resolve_is_removed(text: str, kind: str) -> None:
    allowed = draft(items_for_human_review=[text, "A person confirms the duration."])

    kinds = {k for where, k in found(allowed) if where == "items_for_human_review[0]"}

    assert kind in kinds
    kept, _ = final(allowed)
    assert kept["items_for_human_review"] == ["A person confirms the duration."]


@pytest.mark.parametrize(
    ("read", "text", "unresolved"),
    [
        # (c) is stored as parts; reading one of them is reading 1024.41(c)
        ("reg-x-1024-41.c.1", "12 CFR 1024.41(c) may apply.", False),
        ("reg-x-1024-41.c.2.iv", "See reg-x-1024-41.c for the time limit.", False),
        # another paragraph, or a longer name that only starts the same, is not the same section
        ("reg-x-1024-41.b", "12 CFR 1024.41(c) may apply.", True),
        ("reg-x-1024-41.c.1", "12 CFR 1024.41(f) may apply.", True),
        ("reg-x-1024-41.cc", "12 CFR 1024.41(c) may apply.", True),
        ("reg-x-1024-35.b", "12 CFR 1024.35(b) may apply.", False),
    ],
)
def test_a_section_is_read_when_any_part_stored_under_it_was_read(
    read: str, text: str, unresolved: bool
) -> None:
    pillar = replace(check(), retrieved=frozenset({read}))
    kinds = {kind for kind, _ in pillar.problems(text)}
    assert ("unresolved citation" in kinds) is unresolved


def test_without_a_pillar_check_the_other_reports_are_checked_as_before() -> None:
    plain = DraftSpec(
        task="underwriting_writer",
        prompt_id="uw-writer@1",
        output_model=LmDraftV2,
        variables=lambda fixes: {},
        evidence="",
        allowed=set(),
    )
    value = {"potential_risks": ["The forbearance conditions are met."]}
    assert code_checks(plain, value, get_agents_config()) == []


@pytest.mark.parametrize(
    "wording",
    [
        "The rules did not reach repayment_plan.",
        "This option was not reached.",
        "The rules never reached it.",
    ],
)
def test_a_checked_option_may_not_be_called_not_reached(wording: str) -> None:
    value = draft(option_reasons=[{"option": "repayment_plan", "reason": wording}])

    assert found(value) == [("option_reasons[0].reason", "wrong option status")]
    kept, removed = final(value)
    assert kept["option_reasons"] == []
    assert [r["reason"] for r in removed] == ["wrong option status"]


def test_a_paragraph_loses_only_the_sentence_calling_a_checked_option_not_reached() -> None:
    value = draft(lender_view="The arrears are 5,160.00. Forbearance was not reached.")

    kept, _ = final(value)

    assert kept["lender_view"] == "The arrears are 5,160.00."


@pytest.mark.parametrize(
    "wording",
    [
        "All conditions are met, so a short sale was not reached.",
        "Later options are not reached once one has its conditions met.",
        "In this hypothetical case the repayment plan would not be reached.",
        "The surplus does not reach the amount a repayment plan needs.",
    ],
)
def test_other_uses_of_not_reached_are_left_alone(wording: str) -> None:
    value = draft(lender_view=wording)

    assert "wrong option status" not in [kind for _, kind in found(value)]


def test_an_item_suggesting_an_override_is_returned_to_the_writer() -> None:
    suggesting = draft(
        items_for_human_review=[
            "Whether the duration should be overridden to resolved.",
            "Confirm the hardship duration.",
        ]
    )

    assert found(suggesting) == [
        ("items_for_human_review[0]", "suggests changing a recorded value"),
        ("items_for_human_review[0]", "mentions a change nobody made"),
    ]


def test_an_override_nobody_made_and_documented_expenses_are_returned_to_the_writer() -> None:
    wrong = draft(
        borrower_situation="Pay fell. The documented expenses are higher than the income.",
        items_for_human_review=["Check the hardship override."],
    )

    assert found(wrong) == [
        ("borrower_situation", "calls expenses documented"),
        ("items_for_human_review[0]", "mentions a change nobody made"),
    ]
