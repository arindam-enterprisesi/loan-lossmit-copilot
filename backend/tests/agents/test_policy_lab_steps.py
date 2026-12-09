"""What the advisor is told about a tested candidate."""

from typing import Any

from app.agents.policy_lab.steps import candidate_text

TODAY = {"within_rate": "0.6351", "estimated_bad_rate": "0.0224"}


def candidate(later: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "id": "C-01",
        "passes": True,
        "changes": [],
        "guards": [],
        "newly_within": 290,
        "no_longer_within": 0,
        "within_rate": "0.6880",
        "estimated_bad_rate": "0.0216",
        "not_accepted_before": False,
        "later": later,
    }


def test_each_result_names_its_period_and_later_figures_read_as_percentages() -> None:
    later = {"passes": False, "within_rate": "0.6902", "estimated_bad_rate": "0.0231"}

    text = candidate_text(candidate(later), TODAY)

    assert "passes every guard on the earlier period: yes" in text
    assert "passes every guard on the later period: no" in text
    assert "69.02% within limits" in text and "2.31%" in text
    assert "0.6902" not in text


def test_without_a_later_period_no_period_is_named() -> None:
    text = candidate_text(candidate(None), TODAY)

    assert "passes every guard: yes" in text and "period" not in text
