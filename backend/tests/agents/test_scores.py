"""What the live charts count, from the reasons the checks give."""

from app.agents.loss_mitigation import final_wording
from app.agents.scores import draft_scores, from_reasons, report_scores
from app.services import draft_checks


def test_each_family_of_reason_is_counted() -> None:
    scores = from_reasons(
        [
            "unverified figure",
            "a figure is not in the passage: 12",
            "a figure that was not given",
            "a figure that was not looked up: 987",
            "cites a figure no tool call returned",
            draft_checks.UNMATCHED_FIGURE,
            final_wording.DECISION_WORDING,
            draft_checks.DECISION_WORDING,
            "decision wording: approve",
            "a point that cites no figure",  # a missing citation, not an unknown figure
            draft_checks.UNMATCHED_DATE,
        ]
    )

    assert scores == {
        "checks_removed": 11,
        "decision_wording": 3,
        "unverified_figures": 6,
        "agent_failed": 0,
    }


def test_a_report_counts_the_writing_and_the_research() -> None:
    scores = report_scores(
        {
            "removed": [{"where": "a", "reason": "decision wording", "text": "not counted"}],
            "research": {"removed": [{"where": "b", "reason": "a figure that was not given"}]},
            "agents_failed": {"writer": "TimeoutError"},
        }
    )

    assert scores == {
        "checks_removed": 2,
        "decision_wording": 1,
        "unverified_figures": 1,
        "agent_failed": 1,
    }
    assert report_scores({})["checks_removed"] == 0


def test_a_section_the_drafter_never_wrote_is_a_failed_step_not_a_removal() -> None:
    scores = draft_scores([{"check": draft_checks.NOT_WRITTEN}, {"check": draft_checks.PROMISE}])

    assert (scores["agent_failed"], scores["checks_removed"]) == (1, 1)
