"""The labelled questions for judging the routing decision model."""

import csv
from collections import Counter

from app.llm.checks import decision_words
from app.llm.env import REPO_ROOT

PATH = REPO_ROOT / "data" / "evaluation" / "routing_questions.csv"


def test_questions_are_balanced_and_well_formed() -> None:
    with PATH.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 40
    assert len({r["id"] for r in rows}) == 40
    assert len({r["question"] for r in rows}) == 40
    assert Counter(r["expected_tier"] for r in rows) == {"light": 20, "standard": 20}
    assert set(r["surface"] for r in rows) == {"portfolio_chat", "policy_chat", "guideline_answer"}
    halves = Counter((r["split"], r["expected_tier"]) for r in rows)
    assert set(halves) == {(s, t) for s in ("tune", "score") for t in ("light", "standard")}
    assert min(halves.values()) >= 8
    for row in rows:
        assert not decision_words(f"{row['question']} {row['previous_exchange']}"), row["id"]
