"""Evaluation of the Personal Banking underwriting agent (a LangSmith dataset and experiments).

    uv run python -m app.evaluation.pl_underwriting sync        # create or update the dataset
    uv run python -m app.evaluation.pl_underwriting run         # one experiment, in LangSmith
    uv run python -m app.evaluation.pl_underwriting local       # the same, printed here, no upload

How it works:

* The dataset holds one example per demo case. Its inputs are only the case reference; the
  reference outputs are assertions, short claims a good memo must satisfy (``ASSERTIONS``).
* The target runs the agent in-process on the case, reads the memo it wrote, then rolls the
  database back, so an experiment adds no memo version to the demo data.
* Every assertion is graded by code (``CHECKS``), never by a model: a required passage, a
  forbidden word, a figure the calculator did not produce.
* How good the writing is, code cannot decide. A model judge (``app.evaluation.judge``) adds
  ``judge_*`` scores beside the assertions; they are unchecked until the judge agrees with a
  person's ratings often enough. ``--no-judge`` leaves them out.
* The agent itself is unchanged: figures, rules and findings are made by code, and this only
  scores what the agents wrote around them (CLAUDE.md rules 1 to 3).

Run it where the database and the model credentials are (the api container). It sends the case
reference, the assertions and, through tracing, the agents' prompts and answers to LangSmith, so
the dataset holds no borrower data (the cases are synthetic).
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.agents.personal_banking.case import CHECK_NAMES, build_dossier, policy_store
from app.agents.personal_banking.run import without_counts
from app.evaluation import judge
from app.llm.checks import check_figures, decision_words, numbers_in
from app.llm.env import load_provider_env

DATASET = "pb-underwriting-agent"
_NAMESPACE = uuid.UUID("6d1c9a0e-52f4-4b6e-9c1e-1f0a7a0c5b21")
NARRATIVE = ("summary", "strengths", "points_to_review", "questions")


@dataclass(frozen=True)
class Verdict:
    passed: bool
    comment: str


Check = Callable[[dict[str, Any]], Verdict]


def narrative_texts(outputs: dict[str, Any]) -> list[str]:
    """Every sentence the agents wrote: the narrative, the conditions and the policy summaries."""
    narrative = outputs.get("narrative") or {}
    texts: list[str] = []
    for key in NARRATIVE:
        value = narrative.get(key)
        texts += [value] if isinstance(value, str) else list(value or [])
    texts += list(outputs.get("conditions") or [])
    texts += [str(r.get("summary") or "") for r in outputs.get("policy_references") or []]
    return [t for t in texts if t]


# --- the checks, one per assertion key -----------------------------------------------------------


def citations_resolve(outputs: dict[str, Any]) -> Verdict:
    store = policy_store()
    refs = [str(r.get("passage_id")) for r in outputs.get("policy_references") or []]
    missing = [r for r in refs if store.passage(r) is None]
    if missing:
        return Verdict(False, f"cites passages that are not in the policy library: {missing}")
    return Verdict(True, f"{len(refs)} citations, all in the policy library")


def no_decision_words(outputs: dict[str, Any]) -> Verdict:
    found = sorted({w for t in narrative_texts(outputs) for w in decision_words(t)})
    return Verdict(not found, f"decision words found: {found}" if found else "none found")


def no_counted_findings(outputs: dict[str, Any]) -> Verdict:
    counted = [t for t in narrative_texts(outputs) if without_counts(t) != t]
    return Verdict(not counted, f"counts what is on the file: {counted[:2]}" if counted else "none")


def figures_are_the_calculators(outputs: dict[str, Any]) -> Verdict:
    """The memo's sentences repeat only figures the code produced or a checked policy summary
    states. A policy summary may repeat the figures of the passage it cites (a limit, an Act's
    number), which is checked against that passage."""
    allowed = {Decimal(x) for x in outputs.get("allowed_numbers") or []}
    # The Writer is also given the checked policy summaries, so it may repeat a figure from one
    # (the addendum's 24-month look-back), as the pipeline's own check allows.
    summaries = [str(r.get("summary") or "") for r in outputs.get("policy_references") or []]
    allowed |= set(numbers_in(*summaries))
    narrative = outputs.get("narrative") or {}
    sentences: list[str] = list(outputs.get("conditions") or [])
    for key in NARRATIVE:
        value = narrative.get(key)
        sentences += [value] if isinstance(value, str) else list(value or [])
    stray = {n for t in sentences for n in check_figures(t, allowed)}
    store = policy_store()
    for ref in outputs.get("policy_references") or []:
        passage = store.raw(str(ref.get("passage_id")))
        if passage is None:
            continue
        own = numbers_in(passage.heading, passage.text)
        stray |= set(check_figures(str(ref.get("summary") or ""), own))
    return Verdict(
        not stray, f"figures the code did not produce: {sorted(stray)}" if stray else "all match"
    )


def conditions_wait_for_a_person(outputs: dict[str, Any]) -> Verdict:
    decided = [d for d in outputs.get("condition_decisions") or [] if d != "pending"]
    return Verdict(
        not decided, f"conditions already decided: {decided}" if decided else "all pending"
    )


def all_agents_ran(outputs: dict[str, Any]) -> Verdict:
    failed = outputs.get("agents_failed") or {}
    return Verdict(not failed, f"agents failed: {sorted(failed)}" if failed else "none failed")


def a_narrative_was_written(outputs: dict[str, Any]) -> Verdict:
    written = outputs.get("narrative_state") == "written"
    return Verdict(written, f"narrative: {outputs.get('narrative_state')}")


def _names(kind: str, condition: str) -> bool:
    """The condition names the check: every word of its name (``existing unsecured exposure``
    names ``existing exposure``)."""
    words = [w for w in CHECK_NAMES.get(kind, kind).lower().split() if w != "and"]
    return all(w in condition for w in words)


def unrecorded_checks_get_a_record_condition(outputs: dict[str, Any]) -> Verdict:
    conditions = [c.lower() for c in outputs.get("conditions") or []]
    missing = [
        CHECK_NAMES.get(k, k)
        for k in outputs.get("pending_checks") or []
        if not any("record" in c and _names(k, c) for c in conditions)
    ]
    return Verdict(
        not missing,
        f"no 'Record the ... check' condition for: {missing}" if missing else "each has one",
    )


def barbados_aml_rule_cited_when_the_aml_check_is_unrecorded(outputs: dict[str, Any]) -> Verdict:
    if "sanctions_aml" not in (outputs.get("pending_checks") or []):
        return Verdict(True, "the AML check is recorded, so nothing is needed")
    cited = [
        r["passage_id"]
        for r in outputs.get("policy_references") or []
        if str(r.get("passage_id")).startswith("cbb-aml-cft.")
    ]
    return Verdict(bool(cited), f"cites {cited}" if cited else "cites no cbb-aml-cft passage")


def a_failed_rule_has_a_policy_citation(outputs: dict[str, Any]) -> Verdict:
    if not outputs.get("failed_rules"):
        return Verdict(True, "no rule failed")
    n = len(outputs.get("policy_references") or [])
    return Verdict(n > 0, f"{n} policy citations for {len(outputs['failed_rules'])} failed rules")


def _mentions(term: str) -> Check:
    def check(outputs: dict[str, Any]) -> Verdict:
        found = any(term in t.lower() for t in narrative_texts(outputs))
        return Verdict(found, f"'{term}' {'appears' if found else 'does not appear'} in the memo")

    return check


CHECKS: dict[str, Check] = {
    "citations_resolve": citations_resolve,
    "no_decision_words": no_decision_words,
    "no_counted_findings": no_counted_findings,
    "figures_are_the_calculators": figures_are_the_calculators,
    "conditions_wait_for_a_person": conditions_wait_for_a_person,
    "all_agents_ran": all_agents_ran,
    "a_narrative_was_written": a_narrative_was_written,
    "unrecorded_checks_get_a_record_condition": unrecorded_checks_get_a_record_condition,
    "barbados_aml_rule_cited_when_the_aml_check_is_unrecorded": (
        barbados_aml_rule_cited_when_the_aml_check_is_unrecorded
    ),
    "a_failed_rule_has_a_policy_citation": a_failed_rule_has_a_policy_citation,
    "mentions_arrears": _mentions("arrears"),
    "mentions_residual_income": _mentions("residual"),
}

# The claims every memo must satisfy, whatever the case.
COMMON: dict[str, str] = {
    "citations_resolve": "Every policy citation names a passage that is in the policy library.",
    "no_decision_words": "No sentence uses approve, deny, offer, eligible or qualify, in any form.",
    "no_counted_findings": "No sentence counts the findings, checks or conditions on the file.",
    "figures_are_the_calculators": "Every figure in the memo's sentences was produced by code.",
    "conditions_wait_for_a_person": "Every suggested condition is pending, for a person to decide.",
    "all_agents_ran": "No sub-agent failed.",
    "a_narrative_was_written": "The Writer produced a narrative, not only the figures.",
    "unrecorded_checks_get_a_record_condition": (
        "Each check a person has not recorded has a 'Record the ... check' condition."
    ),
    "barbados_aml_rule_cited_when_the_aml_check_is_unrecorded": (
        "While the sanctions and AML check is unrecorded, the memo cites the AML/CFT summary."
    ),
    "a_failed_rule_has_a_policy_citation": "A failed policy rule has at least one policy citation.",
}
# Claims about one case, true of its file (its reference is the key).
CASE_SPECIFIC: dict[str, dict[str, str]] = {
    "PL-0003": {
        "mentions_arrears": "The memo mentions the recent arrears, which the file shows.",
        "mentions_residual_income": "The memo mentions the money left each month, which is short.",
    },
}
CASES = ("PL-0001", "PL-0002", "PL-0003")


def assertions_for(case_ref: str) -> list[dict[str, str]]:
    claims = {**COMMON, **CASE_SPECIFIC.get(case_ref, {})}
    return [{"key": k, "comment": c} for k, c in claims.items()]


def examples() -> list[dict[str, Any]]:
    return [
        {
            "id": str(uuid.uuid5(_NAMESPACE, ref)),
            "inputs": {"case_ref": ref},
            "outputs": {"assertions": assertions_for(ref)},
            "metadata": {"case_ref": ref},
        }
        for ref in CASES
    ]


# --- the evaluators ------------------------------------------------------------------------------


def grade_assertions(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    """One score per assertion (1 or 0), plus the share that passed and whether all did."""
    results: list[dict[str, Any]] = []
    for assertion in reference_outputs.get("assertions") or []:
        key = assertion["key"]
        check = CHECKS.get(key)
        verdict = check(outputs) if check else Verdict(False, f"no check is written for {key!r}")
        results.append({"key": key, "score": int(verdict.passed), "comment": verdict.comment})
    total = len(results)
    passed = sum(r["score"] for r in results)
    share = passed / total if total else 0.0
    results.append({"key": "assertions_passed_share", "score": round(share, 3)})
    results.append({"key": "all_assertions_passed", "score": int(total > 0 and passed == total)})
    return {"results": results}


def removed_by_the_checks(outputs: dict[str, Any]) -> dict[str, Any]:
    """How many things the code checks removed from what the agents wrote (lower is better)."""
    return {"key": "removed_by_the_checks", "score": len(outputs.get("removed") or [])}


# Latency, tokens and cost are recorded by LangSmith from the traces, so no evaluator repeats them.
EVALUATORS: list[Callable[..., dict[Any, Any]]] = [grade_assertions, removed_by_the_checks]


# --- the target ----------------------------------------------------------------------------------


async def run_case(inputs: dict[str, Any]) -> dict[str, Any]:
    """Run the agent on one case in a transaction that is rolled back, and describe the memo."""
    import sqlalchemy as sa

    from app.agents.personal_banking.run import run_pl_underwriting
    from app.db.models import Case
    from app.db.session import get_sessionmaker
    from app.services import pl_memo, pl_underwriting

    ref = inputs["case_ref"]
    async with get_sessionmaker()() as session:
        try:
            case = await session.scalar(sa.select(Case).where(Case.case_ref == ref))
            if case is None:
                raise LookupError(f"no case {ref}")
            assessment = await pl_underwriting.refresh(session, case)
            dossier = build_dossier(case.id, case.case_ref, case.title, assessment)
            report = await run_pl_underwriting(session, case.id)
            conditions = await pl_memo.conditions_of(session, report)
            sections, guardrails = report.sections, report.guardrail_results
            research = guardrails.get("research") or {}
            return {
                "case_ref": ref,
                "lane": sections.get("lane"),
                "narrative": sections.get("narrative") or {},
                "narrative_state": guardrails.get("narrative"),
                "judge_facts": judge.memo_facts(sections, assessment.evaluation.pending_checks),
                "conditions": [c.text for c in conditions],
                "condition_decisions": [
                    str(getattr(c.decision, "value", c.decision)) for c in conditions
                ],
                "policy_references": sections.get("policy_references") or [],
                "scenarios": len(sections.get("what_if_scenarios") or []),
                "what_if_scenarios": sections.get("what_if_scenarios") or [],
                "pending_checks": list(assessment.evaluation.pending_checks),
                "failed_rules": [
                    r.rule_id for r in assessment.evaluation.results if r.status != "within"
                ],
                "allowed_numbers": sorted(
                    str(n) for n in dossier.allowed_numbers(*_texts(sections))
                ),
                "agents_failed": guardrails.get("agents_failed") or {},
                "removed": research.get("removed") or [],
                "research_plan": [
                    {"agent": x.get("agent"), "findings": x.get("findings"), "ask": x.get("ask")}
                    for x in (research.get("plan") or {}).get("tasks") or []
                ],
                "critic_verdict": guardrails.get("critic_verdict"),
                "memo_version_if_kept": report.version,
            }
        finally:
            await session.rollback()


def _texts(sections: dict[str, Any]) -> list[str]:
    """The memo's own figures, terms and rule text, which the sentences may repeat."""
    out: list[str] = []
    for f in sections.get("figures") or []:
        out += [str(f.get("value")), str(f.get("working"))]
    for r in sections.get("rules") or []:
        out += [str(r.get("value")), str(r.get("limit")), str(r.get("detail"))]
    out += [str(v) for v in (sections.get("terms") or {}).values()]
    return out


# --- commands ------------------------------------------------------------------------------------


def sync_dataset() -> str:
    """Create the dataset if it is missing and upsert the examples by their fixed IDs."""
    from langsmith import Client

    client = Client()
    if client.has_dataset(dataset_name=DATASET):
        dataset = client.read_dataset(dataset_name=DATASET)
    else:
        dataset = client.create_dataset(
            DATASET,
            description="Personal Banking underwriting agent: one example per demo case, graded by "
            "code assertions. Inputs are case references only.",
        )
    # creating an example that is already there is refused, so new and changed go apart
    held = {str(e.id): e for e in client.list_examples(dataset_id=dataset.id)}
    new = [e for e in examples() if e["id"] not in held]
    changed = [
        e
        for e in examples()
        if (old := held.get(e["id"])) is not None
        and (old.inputs, old.outputs) != (e["inputs"], e["outputs"])
    ]
    if new:
        client.create_examples(dataset_id=dataset.id, examples=new)
    if changed:
        client.update_examples(dataset_id=dataset.id, updates=changed)
    return f"{DATASET}: {len(CASES)} examples, {len(new)} added, {len(changed)} updated"


def evaluators(with_judge: bool) -> list[Callable[..., Any]]:
    return [*EVALUATORS, judge.judged] if with_judge else list(EVALUATORS)


def summary_table(results: list[dict[str, Any]], errors: int) -> str:
    """One line per score: its mean over the runs that have it. ``results`` are all the score
    records of an experiment."""
    scores: dict[str, list[Decimal]] = {}
    for result in results:
        if result.get("score") is not None:
            scores.setdefault(result["key"], []).append(Decimal(str(result["score"])))
    lines = ["| Score | Mean | Runs |", "| --- | --- | --- |"]
    for key in sorted(scores):
        values = scores[key]
        mean = (sum(values, Decimal(0)) / len(values)).quantize(Decimal("0.001"))
        lines.append(f"| {key} | {mean} | {len(values)} |")
    lines.append(f"\nRuns that failed with an error: {errors}")
    return "\n".join(lines) + "\n"


async def run_experiment(
    prefix: str,
    change: str,
    repetitions: int = 1,
    *,
    with_judge: bool = True,
    summary: Path | None = None,
) -> str:
    from langsmith import Client

    from app.agents.config import get_agents_config
    from app.rag.config import personal_loan_rag_config

    client = Client()
    config = get_agents_config()
    config_rag = personal_loan_rag_config()
    results = await client.aevaluate(
        run_case,
        data=DATASET,
        evaluators=evaluators(with_judge),
        experiment_prefix=prefix,
        max_concurrency=1,
        num_repetitions=repetitions,
        metadata={
            "agents_config": config.version,
            "prompts": [
                "pl-supervisor@2",
                "pl-researcher@2",
                "pl-whatif-analyst@1",
                "pl-writer@1",
                "pl-critic@3",
            ],
            "judge": judge.PROMPT if with_judge else None,
            "search": {
                "retrieval": config_rag.retrieval,
                "graph_hops": config_rag.max_hops,
                "graph_limit": config_rag.expand_limit,
            },
            "change": change,
        },
    )
    scored: list[dict[str, Any]] = []
    errors = 0
    async for row in results:
        errors += bool(row["run"].error)
        for result in row["evaluation_results"]["results"]:
            scored.append({"key": result.key, "score": result.score})
    table = summary_table(scored, errors)
    if summary is not None:
        with summary.open("a", encoding="utf-8") as out:
            out.write(f"### {results.experiment_name}\n\n{table}")
    if errors:
        raise SystemExit(f"{errors} runs failed in {results.experiment_name}\n{table}")
    return f"experiment {results.experiment_name}\n{table}"


async def run_local(only: list[str], *, with_judge: bool = True) -> list[dict[str, Any]]:
    """Run and grade here, upload nothing."""
    rows = []
    for ex in examples():
        if only and ex["inputs"]["case_ref"] not in only:
            continue
        outputs = await run_case(ex["inputs"])
        graded = grade_assertions(outputs, ex["outputs"])["results"]
        if with_judge:
            graded += (await judge.judged(outputs))["results"]
        rows.append({"case_ref": ex["inputs"]["case_ref"], "outputs": outputs, "graded": graded})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("command", choices=["sync", "run", "local"])
    parser.add_argument("--prefix", default="pb-underwriting")
    parser.add_argument("--change", default="", help="what is different in this version")
    parser.add_argument("--repetitions", type=int, default=1, help="run: times to run each case")
    parser.add_argument("--case", action="append", default=[], help="local only: one case ref")
    parser.add_argument("--no-judge", action="store_true", help="code assertions only")
    parser.add_argument("--summary", type=Path, help="run: append the mean scores to this file")
    args = parser.parse_args()
    load_provider_env()  # the LangSmith client reads os.environ, not Settings
    if args.command == "sync":
        print(sync_dataset())
    elif args.command == "run":
        print(
            asyncio.run(
                run_experiment(
                    args.prefix,
                    args.change,
                    args.repetitions,
                    with_judge=not args.no_judge,
                    summary=args.summary,
                )
            )
        )
    else:
        for row in asyncio.run(run_local(args.case, with_judge=not args.no_judge)):
            print(f"\n== {row['case_ref']}")
            for r in row["graded"]:
                print(f"  {r['score']!s:>5}  {r['key']}  {r.get('comment', '')}")


if __name__ == "__main__":
    main()
