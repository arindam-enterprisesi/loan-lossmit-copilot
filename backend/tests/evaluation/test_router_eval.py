"""How the router evaluation counts. No model is called."""

from app.evaluation.router_eval import Row, evaluate, keyword_rule, load_rows, percentile_95
from app.llm.routing import Choice

ROWS = [
    Row("a", "score", "How many cases are open?", "", "light"),
    Row("b", "score", "Why is this case flagged?", "", "standard"),
]


def test_a_chooser_that_matches_the_labels_passes_when_it_beats_the_keyword_rule() -> None:
    rows = [ROWS[0], Row("c", "score", "Go through each case.", "", "standard")]
    report, passed = evaluate(rows, lambda row: Choice(row.expected, "chosen", 0.5, 0.1))
    assert passed
    assert "Keyword rule: 0.50" in report


def test_hard_questions_on_light_and_failed_calls_do_not_pass() -> None:
    report, passed = evaluate(ROWS, lambda row: Choice("light", "chosen", 0.9, 0.1))
    assert not passed
    assert "Hard questions sent to light: 1.00" in report

    report, passed = evaluate(ROWS, lambda row: Choice(row.expected, "failed", None, 0.1))
    assert not passed
    assert "Calls that failed: 2" in report


def test_the_keyword_rule_and_the_percentile() -> None:
    assert [keyword_rule(r) for r in ROWS] == ["light", "standard"]
    assert percentile_95([float(n) for n in range(1, 21)]) == 19.0
    assert len(load_rows()) == 40
