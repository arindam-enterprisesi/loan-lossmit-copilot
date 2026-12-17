"""The Personal Banking agent's evaluation: the dataset and the code checks, with no LangSmith."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any

import pytest

from app.evaluation import pl_underwriting
from app.evaluation.pl_underwriting import (
    CASES,
    CHECKS,
    assertions_for,
    examples,
    grade_assertions,
    removed_by_the_checks,
)


def good() -> dict[str, Any]:
    """A memo that meets every claim, for a file whose three person-checks are unrecorded."""
    return {
        "case_ref": "PL-0003",
        "narrative": {
            "summary": "Trevor applied for BBD 8,000.00 over 36 months with recent arrears.",
            "strengths": ["The debt service ratio of 26.00% is within the target."],
            "points_to_review": ["Residual income of BBD -807.58 is outside policy."],
            "questions": ["Can the borrower explain the arrears?"],
        },
        "narrative_state": "written",
        "conditions": [
            "Record the employer verification check.",
            "Record the sanctions and AML check.",
            "Record the existing exposure check.",
        ],
        "condition_decisions": ["pending", "pending", "pending"],
        "policy_references": [
            {"passage_id": "cbb-aml-cft.pep", "summary": "A summary of the AML/CFT Guideline."},
            {"passage_id": "cp-v09.s19", "summary": "AML, sanctions and fraud controls."},
        ],
        "pending_checks": ["employer", "sanctions_aml", "existing_exposure"],
        "failed_rules": ["R-RESIDUAL"],
        "allowed_numbers": ["8000.00", "36", "26.00", "807.58"],
        "agents_failed": {},
        "removed": [],
    }


def scores(outputs: dict[str, Any], case_ref: str = "PL-0003") -> dict[str, int]:
    reference = {"assertions": assertions_for(case_ref)}
    graded = grade_assertions(outputs, reference)["results"]
    return {r["key"]: r["score"] for r in graded}


def test_the_good_memo_meets_every_assertion() -> None:
    result = scores(good())
    assert all(v == 1 for v in result.values()), result
    assert result["all_assertions_passed"] == 1
    assert result["assertions_passed_share"] == 1


def test_every_assertion_in_the_dataset_has_a_check() -> None:
    for example in examples():
        for assertion in example["outputs"]["assertions"]:
            assert assertion["key"] in CHECKS
            assert assertion["comment"].endswith(".")


def test_the_dataset_holds_case_references_only_with_stable_ids() -> None:
    first, second = examples(), examples()
    assert [e["id"] for e in first] == [e["id"] for e in second]
    assert len({e["id"] for e in first}) == len(CASES)
    for example in first:
        assert set(example["inputs"]) == {"case_ref"}
        assert example["inputs"]["case_ref"] in CASES


@pytest.mark.parametrize(
    ("change", "failing"),
    [
        (lambda o: o["narrative"].update(summary="This should be approved."), "no_decision_words"),
        (
            lambda o: o["narrative"].update(summary="There are three issues with arrears."),
            "no_counted_findings",
        ),
        (
            lambda o: o["narrative"].update(summary="The ratio is 27.00%, with arrears."),
            "figures_are_the_calculators",
        ),
        (
            lambda o: o["condition_decisions"].__setitem__(0, "accepted"),
            "conditions_wait_for_a_person",
        ),
        (lambda o: o.update(agents_failed={"critic": "timed out"}), "all_agents_ran"),
        (lambda o: o.update(narrative_state="not available"), "a_narrative_was_written"),
        (
            lambda o: o.update(conditions=["Record the employer verification check."]),
            "unrecorded_checks_get_a_record_condition",
        ),
        (
            lambda o: o.update(policy_references=[{"passage_id": "cp-v09.s19", "summary": "x"}]),
            "barbados_aml_rule_cited_when_the_aml_check_is_unrecorded",
        ),
        (
            lambda o: o.update(policy_references=[{"passage_id": "cp-v09.s999", "summary": "x"}]),
            "citations_resolve",
        ),
        (lambda o: o.update(policy_references=[]), "a_failed_rule_has_a_policy_citation"),
        (
            lambda o: o["narrative"].update(summary="Trevor applied.", questions=[]),
            "mentions_arrears",
        ),
    ],
)
def test_each_fault_fails_its_own_assertion(change: Any, failing: str) -> None:
    outputs = copy.deepcopy(good())
    change(outputs)
    result = scores(outputs)
    assert result[failing] == 0, result
    assert result["all_assertions_passed"] == 0


def test_the_aml_rule_is_not_needed_once_the_aml_check_is_recorded() -> None:
    outputs = good()
    outputs["pending_checks"] = ["employer"]
    outputs["conditions"] = ["Record the employer verification check."]
    outputs["policy_references"] = [{"passage_id": "cp-v09.s7", "summary": "Employer checks."}]
    assert scores(outputs)["barbados_aml_rule_cited_when_the_aml_check_is_unrecorded"] == 1


def test_an_assertion_without_a_check_fails_instead_of_passing() -> None:
    graded = grade_assertions(good(), {"assertions": [{"key": "invented", "comment": "x."}]})
    first = graded["results"][0]
    assert first["score"] == 0
    assert "no check is written" in first["comment"]


def test_the_checks_report_what_they_removed() -> None:
    assert removed_by_the_checks({"removed": [{}, {}]})["score"] == 2
    assert removed_by_the_checks({})["score"] == 0


def test_a_policy_summary_may_repeat_the_figures_of_its_own_passage() -> None:
    outputs = good()
    outputs["policy_references"] = [
        {
            "passage_id": "cbb-aml-cft.records",
            "summary": "Records are kept for five years (Act 2011-23).",
        }
    ]
    assert scores(outputs)["figures_are_the_calculators"] == 1
    outputs["policy_references"][0]["summary"] = "Records are kept for 9 years."
    assert scores(outputs)["figures_are_the_calculators"] == 0


def test_a_record_condition_may_name_the_check_in_other_words() -> None:
    outputs = good()
    outputs["conditions"] = [
        "Record the employer verification check, with direct contact.",
        "Record the sanctions and AML/CFT checks.",
        "Record the existing unsecured exposure check.",
    ]
    assert scores(outputs)["unrecorded_checks_get_a_record_condition"] == 1


def test_a_sentence_may_repeat_a_figure_from_a_checked_policy_summary() -> None:
    outputs = good()
    outputs["narrative"]["summary"] = "Arrears within 24 months are flagged for review."
    assert scores(outputs)["figures_are_the_calculators"] == 0
    outputs["policy_references"].append(
        {"passage_id": "bb-addendum.BB-18", "summary": "Arrears of 60 days within 24 months."}
    )
    assert scores(outputs)["figures_are_the_calculators"] == 1


def test_the_env_file_is_loaded_before_a_command_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The LangSmith client reads ``os.environ``; a run on the host only has ``.env``."""
    done: list[str] = []
    monkeypatch.setattr(pl_underwriting, "load_provider_env", lambda: done.append("env"))
    monkeypatch.setattr(pl_underwriting, "sync_dataset", lambda: done.append("sync") or "ok")
    monkeypatch.setattr("sys.argv", ["pl_underwriting", "sync"])

    pl_underwriting.main()

    assert done == ["env", "sync"]


def test_sync_adds_what_is_missing_and_updates_only_what_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    same, stale, missing = pl_underwriting.examples()
    held = [
        SimpleNamespace(id=same["id"], inputs=same["inputs"], outputs=same["outputs"]),
        SimpleNamespace(id=stale["id"], inputs=stale["inputs"], outputs={"assertions": []}),
    ]
    sent: dict[str, list[str]] = {}

    class FakeClient:
        def has_dataset(self, **_: Any) -> bool:
            return True

        def read_dataset(self, **_: Any) -> Any:
            return SimpleNamespace(id="dataset")

        def list_examples(self, **_: Any) -> list[Any]:
            return held

        def create_examples(self, *, examples: list[dict[str, Any]], **_: Any) -> None:
            sent["added"] = [e["id"] for e in examples]

        def update_examples(self, *, updates: list[dict[str, Any]], **_: Any) -> None:
            sent["updated"] = [e["id"] for e in updates]

    monkeypatch.setattr("langsmith.Client", FakeClient)

    said = pl_underwriting.sync_dataset()

    assert sent == {"added": [missing["id"]], "updated": [stale["id"]]}
    assert said.endswith("3 examples, 1 added, 1 updated")
