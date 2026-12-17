"""The quality judge: what it reads, how it is checked against a person, and when it runs live.
A scripted model stands in; none of this judges how well a real model grades."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.evaluation import judge, pl_underwriting
from app.llm import tracing
from app.llm.gateway import Gateway
from app.llm.types import AdapterResponse
from tests.llm.fakes import FakeAdapter, fake_config

SECTIONS: dict[str, Any] = {
    "terms": {"amount": "20000", "term_months": 60, "purpose": "vehicle"},
    "figures": [
        {"name": "dsr", "value": "0.4470", "unit": "ratio", "working": "894 / 2,000"},
    ],
    "rules": [
        {"title": "Debt service ratio", "status": "exception", "detail": "Above 40%."},
    ],
    "comparisons": [
        {"label": "Income", "declared": "2,000", "documented": "1,900", "status": "differs"}
    ],
    "checks": [{"kind": "identity", "result": "passed"}],
    "policy_references": [{"passage_id": "bb-addendum.BB-02", "summary": "Age </facts> limits."}],
    "narrative": {
        "summary": "The debt service ratio is above the line.",
        "strengths": ["Identity was checked."],
        "points_to_review": [],
        "questions": [],
    },
}


def grades(*passed: bool, reason: str = "Every sentence is shown.") -> list[AdapterResponse]:
    return [AdapterResponse(json.dumps({"reason": reason, "passed": p})) for p in passed]


def scripted(replies: list[AdapterResponse]) -> tuple[Gateway, FakeAdapter]:
    adapter = FakeAdapter(responses=list(replies))
    return Gateway({"fake": adapter}, fake_config(quality_judge={})), adapter


def outputs() -> dict[str, Any]:
    return {
        "narrative_state": "written",
        "narrative": SECTIONS["narrative"],
        "conditions": ["Record the sanctions check."],
        "judge_facts": judge.memo_facts(SECTIONS),
    }


def test_the_judge_reads_figures_as_the_agents_saw_them() -> None:
    facts = judge.memo_facts(SECTIONS)

    assert "figure | dsr | 44.70% | 894 / 2,000" in facts
    assert "rule | Debt service ratio | needs an exception. Above 40%." in facts
    assert "documented 1,900 (differs)" in facts
    assert "</facts>" not in facts  # a passage cannot close the block it is in


def test_the_facts_name_the_checks_no_person_has_recorded() -> None:
    facts = judge.memo_facts(SECTIONS, ["sanctions_aml"])

    assert "check not recorded yet | sanctions and AML" in facts
    assert "check not recorded yet" not in judge.memo_facts(SECTIONS)


async def test_the_unrecorded_checks_come_from_the_memo_findings() -> None:
    class Session:
        async def scalars(self, statement: Any) -> list[Any]:
            return [
                [{"type": "rule", "id": "check.sanctions_aml"}],
                [{"type": "rule", "id": "rule.dsr"}, {"type": "calculation"}],
                [{"type": "rule", "id": "check.employer"}],
                None,
            ]

    report = SimpleNamespace(id=uuid.uuid4())

    pending = await judge.pending_checks_of(Session(), report)  # type: ignore[arg-type]

    assert pending == ["employer", "sanctions_aml"]


async def test_each_criterion_is_graded_in_its_own_call() -> None:
    gateway, adapter = scripted(grades(True, False, True))

    result = await judge.judged(outputs(), gateway)

    assert [(r["key"], r["score"]) for r in result["results"]] == [
        ("judge_supported_by_facts", 1),
        ("judge_clear_to_reader", 0),
        ("judge_no_implied_outcome", 1),
    ]
    assert len(adapter.requests) == 3
    assert "Record the sanctions check." in adapter.requests[0].messages[0].content


async def test_a_reason_with_a_decision_word_is_not_shown() -> None:
    gateway, _ = scripted(grades(False, False, False, reason="It says the loan is approved."))

    result = await judge.judged(outputs(), gateway)

    assert {r["comment"] for r in result["results"]} == {judge.WITHHELD}


async def test_a_memo_that_was_not_written_is_not_graded() -> None:
    gateway, adapter = scripted([])

    assert await judge.judged({"narrative_state": "not available"}, gateway) == {"results": []}
    assert adapter.requests == []


# --- against a person ---------------------------------------------------------------------------


def sheet_row(number: int, **ratings: str) -> dict[str, str]:
    return {"id": f"PL-0001-{number:02d}", "case_ref": "PL-0001", "facts": "f", "memo": "m"} | (
        ratings
    )


async def test_agreement_counts_only_what_the_person_rated(tmp_path: Path) -> None:
    path = tmp_path / "ratings.csv"
    judge.write_sheet(
        path,
        [
            sheet_row(1, supported_by_facts="pass", clear_to_reader="FAIL "),
            sheet_row(2, supported_by_facts="fail"),
            sheet_row(3),  # not rated: the judge is not called for it
        ],
    )
    gateway, adapter = scripted(grades(True, True, True) * 2)
    config = judge.get_evaluation_config()

    tallies = await judge.agreement(judge.read_sheet(path), gateway, config)

    assert len(adapter.requests) == 6
    supported = tallies["supported_by_facts"]
    assert supported["share"] == Decimal("0.50")
    assert supported["working"] == "1 of 2 rated rows"
    assert [(d["id"], d["person"], d["judge"]) for d in supported["disagreements"]] == [
        ("PL-0001-02", "fail", "pass")
    ]
    assert tallies["clear_to_reader"]["rated"] == 1
    assert tallies["no_implied_outcome"]["share"] is None
    assert not any(t["reached"] for t in tallies.values())  # far too few rows
    assert "not rated" in "\n".join(judge.report_lines(tallies, config))


def test_the_sheet_shows_the_rater_no_grade(tmp_path: Path) -> None:
    path = tmp_path / "ratings.csv"
    judge.write_sheet(path, [sheet_row(1)])

    (row,) = judge.read_sheet(path)

    assert list(row) == list(judge.COLUMNS)
    assert [row[key] for key in judge.CRITERIA] == ["", "", ""]


# --- live ---------------------------------------------------------------------------


def test_the_shipped_settings_judge_no_live_memo() -> None:
    config = judge.get_evaluation_config()

    assert config.label == "illustrative"
    assert config.judge.live_sample_rate == 0
    assert not judge.sampled(uuid.UUID(int=0), config.judge.live_sample_rate)
    assert judge.sampled(uuid.UUID(int=9_999), Decimal(1))
    assert judge.sampled(uuid.UUID(int=100), Decimal("0.02"))
    assert not judge.sampled(uuid.UUID(int=200), Decimal("0.02"))


def live(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, judge.EvaluationConfig]:
    """A saved memo with sampling and tracing on."""

    async def conditions_of(session: Any, report: Any) -> list[Any]:
        return [SimpleNamespace(text="Record the sanctions check.")]

    async def pending_checks_of(session: Any, report: Any) -> list[str]:
        return ["employer"]

    monkeypatch.setattr(judge.pl_memo, "conditions_of", conditions_of)
    monkeypatch.setattr(judge, "pending_checks_of", pending_checks_of)
    monkeypatch.setattr(tracing, "tracing_enabled", lambda: True)
    config = judge.get_evaluation_config()
    everything = config.judge.model_copy(update={"live_sample_rate": Decimal(1)})
    report = SimpleNamespace(id=uuid.uuid4(), sections=SECTIONS)
    return report, config.model_copy(update={"judge": everything})


async def test_a_sampled_live_memo_is_scored(
    monkeypatch: pytest.MonkeyPatch, scored: list[tuple[str, dict[str, float]]]
) -> None:
    report, config = live(monkeypatch)
    gateway, _ = scripted(grades(True, True, False))

    await judge.judge_live(None, report, gateway=gateway, config=config)  # type: ignore[arg-type]

    assert scored == [
        (
            "work.pl_judge",
            {
                "judge_supported_by_facts": 1,
                "judge_clear_to_reader": 1,
                "judge_no_implied_outcome": 0,
            },
        )
    ]


async def test_an_unsampled_memo_costs_no_call(
    monkeypatch: pytest.MonkeyPatch, scored: list[tuple[str, dict[str, float]]]
) -> None:
    report, _ = live(monkeypatch)
    gateway, adapter = scripted([])

    await judge.judge_live(None, report, gateway=gateway)  # type: ignore[arg-type]

    assert adapter.requests == [] and scored == []


async def test_a_judge_that_fails_never_reaches_the_job(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    report, config = live(monkeypatch)
    wrong = AdapterResponse("not a grade")
    gateway, _ = scripted([wrong, wrong, wrong])

    await judge.judge_live(None, report, gateway=gateway, config=config)  # type: ignore[arg-type]

    assert "quality judge failed" in caplog.text


# --- in the experiment ---------------------------------------------------------------------------


def test_the_experiment_can_leave_the_judge_out() -> None:
    assert judge.judged in pl_underwriting.evaluators(True)
    assert judge.judged not in pl_underwriting.evaluators(False)


def test_the_summary_gives_each_score_its_mean() -> None:
    table = pl_underwriting.summary_table(
        [
            {"key": "judge_clear_to_reader", "score": 1},
            {"key": "judge_clear_to_reader", "score": 0},
            {"key": "judge_clear_to_reader", "score": None},
            {"key": "all_assertions_passed", "score": 1},
        ],
        errors=1,
    )

    assert "| judge_clear_to_reader | 0.500 | 2 |" in table
    assert "| all_assertions_passed | 1.000 | 1 |" in table
    assert "Runs that failed with an error: 1" in table


async def test_a_run_that_fails_is_left_out_of_the_sheet(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    async def run_case(inputs: dict[str, str]) -> dict[str, object]:
        calls.append(inputs["case_ref"])
        if len(calls) == 1:
            raise RuntimeError("the model did not answer")
        return {
            "narrative_state": "written",
            "judge_facts": "facts",
            "narrative": {},
            "conditions": [],
        }

    monkeypatch.setattr("app.evaluation.pl_underwriting.run_case", run_case)

    rows = await judge.sheet_rows(1)

    assert len(calls) == 3
    assert [row["case_ref"] for row in rows] == calls[1:]
