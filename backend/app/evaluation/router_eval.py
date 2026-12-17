"""Is the decision model good enough to route questions? (docs/model-routing-plan.md, section 6).

Scores it on the labelled questions in ``data/evaluation/routing_questions.csv`` against two
simple choosers: always standard, and a keyword rule. The ``tune`` half is for wording the two
choices in ``config/routing.yaml``; only the ``score`` half says whether it passes.

From ``backend/``:

    uv run python -m app.evaluation.router_eval --split tune
    uv run python -m app.evaluation.router_eval --split score --use d1_hosted

The questions are made up: hosted decision models may train on what they receive.
"""

from __future__ import annotations

import argparse
import csv
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from app.llm.env import REPO_ROOT
from app.llm.routing import LIGHT, STANDARD, Choice, Tier, load_routing_config, route_question

QUESTIONS = REPO_ROOT / "data" / "evaluation" / "routing_questions.csv"
KEYWORDS = re.compile(r"\b(why|compare|explain|differ\w*|how do|relate|summari[sz]e)\b", re.I)


@dataclass(frozen=True)
class Row:
    id: str
    split: str
    question: str
    previous: str
    expected: Tier


@dataclass(frozen=True)
class Score:
    agreement: Decimal
    hard_to_light: Decimal  # share of the standard questions that went to light


def load_rows(path: Path = QUESTIONS) -> list[Row]:
    with path.open(encoding="utf-8", newline="") as handle:
        return [
            Row(
                r["id"],
                r["split"],
                r["question"],
                r["previous_exchange"],
                LIGHT if r["expected_tier"] == LIGHT else STANDARD,
            )
            for r in csv.DictReader(handle)
        ]


def keyword_rule(row: Row) -> Tier:
    return STANDARD if KEYWORDS.search(row.question) else LIGHT


def score(rows: Sequence[Row], tiers: Sequence[Tier]) -> Score:
    pairs = list(zip(rows, tiers, strict=True))
    hard = [t for r, t in pairs if r.expected == STANDARD]
    return Score(
        Decimal(sum(r.expected == t for r, t in pairs)) / len(pairs),
        Decimal(sum(t == LIGHT for t in hard)) / len(hard) if hard else Decimal(0),
    )


def percentile_95(values: Sequence[float]) -> float:
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def evaluate(rows: Sequence[Row], choose: Callable[[Row], Choice]) -> tuple[str, bool]:
    """(the report, whether every pass mark is met)."""
    marks = load_routing_config().pass_marks
    choices = [choose(row) for row in rows]
    model = score(rows, [c.tier for c in choices])
    keyword = score(rows, [keyword_rule(r) for r in rows])
    always = score(rows, [STANDARD] * len(rows))
    slow = percentile_95([c.seconds for c in choices])
    failed = sum(c.reason == "failed" for c in choices)

    lines = ["id | expected | chosen | p(light) | ms"]
    for row, choice in zip(rows, choices, strict=True):
        p = "-" if choice.light_probability is None else f"{choice.light_probability:.2f}"
        mark = "" if choice.tier == row.expected else "  <- differs"
        lines.append(
            f"{row.id} | {row.expected} | {choice.tier} ({choice.reason}) | {p} | "
            f"{choice.seconds * 1000:.0f}{mark}"
        )
    lines += [
        "",
        f"Agreement with the labels: {model.agreement:.2f} (pass: {marks.min_agreement} or more)",
        f"Hard questions sent to light: {model.hard_to_light:.2f} "
        f"(pass: {marks.max_hard_to_light} or less)",
        f"Keyword rule: {keyword.agreement:.2f}. Always standard: {always.agreement:.2f}",
        f"95th percentile time: {slow:.2f} s (pass: {marks.max_p95_seconds} or less)",
        f"Calls that failed: {failed}",
    ]
    passed = (
        failed == 0
        and model.agreement >= marks.min_agreement
        and model.hard_to_light <= marks.max_hard_to_light
        and model.agreement > keyword.agreement
        and Decimal(str(slow)) <= marks.max_p95_seconds
    )
    lines.append(f"Result: {'PASS' if passed else 'FAIL'}")
    return "\n".join(lines), passed


def main(argv: Sequence[str] | None = None) -> int:
    config = load_routing_config()
    parser = argparse.ArgumentParser(description="Score a routing decision model.")
    parser.add_argument("--use", choices=sorted(config.decider.options), default=config.decider.use)
    parser.add_argument("--split", choices=("tune", "score"), required=True)
    args = parser.parse_args(argv)
    rows = [r for r in load_rows() if r.split == args.split]
    print(f"{args.use}, settings {config.version}, {args.split} half, {len(rows)} questions")
    report, passed = evaluate(
        rows, lambda row: route_question(row.question, row.previous, use=args.use)
    )
    print(report)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
