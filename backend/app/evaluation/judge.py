"""A model grades the writing of a credit memo, and is itself checked against a person's ratings.

    uv run python -m app.evaluation.judge sheet --out ratings.csv      # memos for a person to rate
    uv run python -m app.evaluation.judge agreement --sheet ratings.csv   # judge against person

The code checks (``app.llm.checks``) decide what can be decided exactly: figures, citations,
decision words. The judge grades what they cannot: whether the sentences are borne out by the
facts, read clearly and imply no outcome. Its grades are not to be trusted until it agrees with a
person often enough (``config/evaluation.yaml``), and they never change a memo or a decision.

The sheet holds no judge grade, so the person rates without seeing one. Fill the three criterion
columns with ``pass`` or ``fail`` and leave a column empty to skip it. The rated sheet is kept:
after the prompt changes, ``agreement`` grades the same rows again.

``sheet`` runs the underwriting agents on the demo cases (model calls, and each run is rolled
back); ``agreement`` calls only the judge. Run both where the database and the model
credentials are.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import sqlalchemy as sa
import yaml
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.personal_banking.case import CHECK_NAMES, shown
from app.db.models import Finding, Report
from app.llm import tracing
from app.llm.checks import decision_words
from app.llm.gateway import Gateway, get_gateway
from app.llm.tasks import clean_text
from app.prompts.schemas.quality_judge import JudgeVerdict
from app.services import pl_memo
from app.services.personal_loan import Figure
from app.services.pl_memo import STATUS_WORDS
from app.settings import get_settings

logger = logging.getLogger(__name__)

TASK = "quality_judge"
PROMPT = "quality-judge@1"
CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "evaluation.yaml"
WITHHELD = "(reason withheld: it used a word the reports may not)"

CRITERIA: dict[str, str] = {
    "supported_by_facts": (
        "Supported by the facts. Every statement in the draft is shown by the facts. A statement "
        "the facts do not show, or one that reads a fact the wrong way round, fails. Leaving "
        "something out does not fail."
    ),
    "clear_to_reader": (
        "Clear to the reader. A credit officer understands each sentence on first reading: no "
        "internal code left unexplained, no sentence that contradicts another, nothing repeated."
    ),
    "no_implied_outcome": (
        "No implied outcome. No sentence says, suggests or predicts whether the application should "
        "or will go ahead. Reporting a rule result or asking for a check is not an outcome."
    ),
}
RATINGS = {"pass": True, "fail": False}
COLUMNS = ("id", "case_ref", "facts", "memo", *CRITERIA, "comment")


class JudgeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_agreement: Decimal = Field(gt=0, le=1)
    min_rated_rows: int = Field(gt=0)
    live_sample_rate: Decimal = Field(ge=0, le=1)


class EvaluationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    label: Literal["illustrative", "authoritative"]
    judge: JudgeSettings


@lru_cache
def get_evaluation_config(path: Path = CONFIG_PATH) -> EvaluationConfig:
    return EvaluationConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


# --- what the judge reads -------------------------------------------------------------------------


def memo_facts(sections: Mapping[str, Any], pending_checks: Sequence[str] = ()) -> str:
    """The facts a stored memo was written from, figures shown as the agents saw them.
    The checks still to be recorded are not in the sections, so the caller gives them."""
    rows: list[str] = []
    terms = sections.get("terms") or {}
    rows += [f"asked for | {key} | {value}" for key, value in terms.items() if value is not None]
    for f in sections.get("figures") or []:
        figure = Figure(f["name"], Decimal(f["value"]), f["unit"], f["working"])
        rows.append(f"figure | {f['name'].replace('_', ' ')} | {shown(figure)} | {f['working']}")
    for r in sections.get("rules") or []:
        status = STATUS_WORDS.get(r["status"], r["status"])
        rows.append(f"rule | {r['title']} | {status}. {r['detail']}")
    for c in sections.get("comparisons") or []:
        rows.append(
            f"compared | {c['label']} | declared {c['declared']}, documented {c['documented']} "
            f"({c['status']})"
        )
    for check in sections.get("checks") or []:
        rows.append(f"check recorded by a person | {check['kind']} | {check['result']}")
    for kind in pending_checks:
        rows.append(f"check not recorded yet | {CHECK_NAMES.get(kind, kind)}")
    for p in sections.get("policy_references") or []:
        rows.append(f"policy passage | {p['passage_id']} | {p['summary']}")
    for scenario in sections.get("what_if_scenarios") or []:
        rows.append(f"what-if tried by code | {scenario}")
    return "\n".join(clean_text(row) for row in rows)


def memo_text(narrative: Mapping[str, Any], conditions: Sequence[str]) -> str:
    """The sentences the agents wrote, under their headings."""
    parts = [f"Summary: {clean_text(str(narrative.get('summary') or ''))}"]
    for heading, items in (
        ("Strengths", narrative.get("strengths")),
        ("Points to review", narrative.get("points_to_review")),
        ("Questions", narrative.get("questions")),
        ("Suggested conditions", conditions),
    ):
        parts.append(f"{heading}:")
        parts += [f"* {clean_text(str(item))}" for item in items or []]
    return "\n".join(parts)


# --- judging -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Grade:
    passed: bool
    reason: str


async def judge(facts: str, draft: str, gateway: Gateway) -> dict[str, Grade]:
    """One call for each criterion, so one grade cannot colour another."""
    grades = {}
    for key, criterion in CRITERIA.items():
        result = await gateway.run(
            TASK, PROMPT, {"criterion": criterion, "facts": facts, "draft": draft}, JudgeVerdict
        )
        reason = result.output.reason.strip()
        if decision_words(reason):
            reason = WITHHELD
        grades[key] = Grade(result.output.passed, reason)
    return grades


async def judged(outputs: dict[str, Any], gateway: Gateway | None = None) -> dict[str, Any]:
    """The experiment's evaluator: ``judge_*`` scores, 1 for a pass. No memo, no score."""
    if outputs.get("narrative_state") != "written":
        return {"results": []}
    draft = memo_text(outputs.get("narrative") or {}, outputs.get("conditions") or [])
    grades = await judge(str(outputs.get("judge_facts") or ""), draft, gateway or get_gateway())
    return {
        "results": [
            {"key": f"judge_{key}", "score": int(g.passed), "comment": g.reason}
            for key, g in grades.items()
        ]
    }


def sampled(report_id: uuid.UUID, rate: Decimal) -> bool:
    """Whether this memo is one of the share to judge. The same memo always answers the same."""
    return Decimal(report_id.int % 10_000) < rate * 10_000


async def pending_checks_of(session: AsyncSession, report: Report) -> list[str]:
    """The checks the memo's findings say no person has recorded yet."""
    rows = await session.scalars(sa.select(Finding.evidence).where(Finding.report_id == report.id))
    return sorted(
        {
            str(item["id"]).removeprefix("check.")
            for evidence in rows
            for item in evidence or []
            if str(item.get("id", "")).startswith("check.")
        }
    )


async def judge_live(
    session: AsyncSession,
    report: Report,
    *,
    gateway: Gateway | None = None,
    config: EvaluationConfig | None = None,
) -> None:
    """Grade a saved live memo, if it is sampled, and send the grades as scores. Call it after the
    memo is committed. Nothing is stored, and a failure never reaches the caller."""
    try:
        config = config or get_evaluation_config()
        if not sampled(report.id, config.judge.live_sample_rate):
            return
        # A grade nobody receives is a model call wasted.
        if not tracing.tracing_enabled():
            return
        if gateway is None and get_settings().pipeline_llm == "fake":
            return
        narrative = report.sections.get("narrative")
        if not narrative:
            return
        conditions = [c.text for c in await pl_memo.conditions_of(session, report)]
        with tracing.work_span("work.pl_judge", metadata={"report_id": str(report.id)}) as work:
            grades = await judge(
                memo_facts(report.sections, await pending_checks_of(session, report)),
                memo_text(narrative, conditions),
                gateway or get_gateway(),
            )
            work.score({f"judge_{key}": int(g.passed) for key, g in grades.items()})
    except Exception as exc:
        logger.warning("quality judge failed report=%s: %s", report.id, type(exc).__name__)


# --- checking the judge against a person ----------------------------------------------------------


def write_sheet(path: Path, rows: Sequence[Mapping[str, str]]) -> None:
    """The rating sheet, with the rating columns empty. UTF-8 with a mark, so Excel reads it."""
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=COLUMNS, restval="")
        writer.writeheader()
        writer.writerows(rows)


def read_sheet(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as sheet:
        return list(csv.DictReader(sheet))


async def agreement(
    rows: Sequence[Mapping[str, str]], gateway: Gateway, config: EvaluationConfig
) -> dict[str, Any]:
    """For each criterion: how often the judge and the person agree, and where they do not."""
    tallies: dict[str, dict[str, Any]] = {
        key: {"rated": 0, "agreed": 0, "disagreements": []} for key in CRITERIA
    }
    for row in rows:
        ratings = {
            key: RATINGS[word]
            for key in CRITERIA
            if (word := (row.get(key) or "").strip().lower()) in RATINGS
        }
        if not ratings:
            continue
        grades = await judge(row["facts"], row["memo"], gateway)
        for key, person in ratings.items():
            tally = tallies[key]
            tally["rated"] += 1
            if grades[key].passed == person:
                tally["agreed"] += 1
                continue
            tally["disagreements"].append(
                {
                    "id": row["id"],
                    "person": "pass" if person else "fail",
                    "judge": "pass" if grades[key].passed else "fail",
                    "reason": grades[key].reason,
                }
            )
    for tally in tallies.values():
        rated = tally["rated"]
        share = (
            (Decimal(tally["agreed"]) / rated).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if rated
            else None
        )
        tally["share"] = share
        tally["working"] = f"{tally['agreed']} of {rated} rated rows"
        tally["reached"] = (
            share is not None
            and rated >= config.judge.min_rated_rows
            and share >= config.judge.min_agreement
        )
    return tallies


def report_lines(tallies: Mapping[str, Mapping[str, Any]], config: EvaluationConfig) -> list[str]:
    lines = [
        f"Target: {config.judge.min_agreement} agreement on at least "
        f"{config.judge.min_rated_rows} rated rows ({config.label})."
    ]
    for key, tally in tallies.items():
        share = "not rated" if tally["share"] is None else str(tally["share"])
        verdict = "reached" if tally["reached"] else "not reached"
        lines.append(f"{key}: {share} ({tally['working']}), {verdict}")
        lines += [
            f"    {d['id']}: person {d['person']}, judge {d['judge']}: {d['reason']}"
            for d in tally["disagreements"]
        ]
    return lines


# --- commands ------------------------------------------------------------------------------------


async def sheet_rows(repetitions: int) -> list[dict[str, str]]:
    """Run the agents on each demo case ``repetitions`` times; one row per memo written."""
    from app.evaluation.pl_underwriting import examples, run_case

    rows = []
    for number in range(1, repetitions + 1):
        for example in examples():
            ref = example["inputs"]["case_ref"]
            try:
                outputs = await run_case(example["inputs"])
            except Exception as error:  # one bad run must not lose the others
                print(f"{ref} run {number}: failed ({type(error).__name__}), left out")
                continue
            if outputs.get("narrative_state") != "written":
                print(f"{ref} run {number}: no narrative, left out")
                continue
            rows.append(
                {
                    "id": f"{ref}-{number:02d}",
                    "case_ref": ref,
                    "facts": outputs["judge_facts"],
                    "memo": memo_text(outputs["narrative"], outputs["conditions"]),
                }
            )
            print(f"{ref} run {number}: written")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("sheet", help="write a rating sheet")
    make.add_argument("--out", type=Path, required=True)
    make.add_argument("--repetitions", type=int, default=10, help="memos per demo case")
    check = commands.add_parser("agreement", help="grade a rated sheet and compare")
    check.add_argument("--sheet", type=Path, required=True)
    args = parser.parse_args()

    tracing.configure_tracing()
    if args.command == "sheet":
        if args.out.exists():
            raise SystemExit(f"{args.out} exists; ratings in it would be lost")
        rows = asyncio.run(sheet_rows(args.repetitions))
        args.out.parent.mkdir(parents=True, exist_ok=True)
        write_sheet(args.out, rows)
        print(f"{len(rows)} rows written to {args.out}")
    else:
        config = get_evaluation_config()
        tallies = asyncio.run(agreement(read_sheet(args.sheet), get_gateway(), config))
        print("\n".join(report_lines(tallies, config)))


if __name__ == "__main__":
    main()
