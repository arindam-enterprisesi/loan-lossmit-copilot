"""Ask the case trail a question.

uv run python -m app.services.graph.trace list LM-0001                 # the ids you can ask about
uv run python -m app.services.graph.trace why LM-0001 <id>             # what it rests on (Postgres)
uv run python -m app.services.graph.trace why LM-0001 <id> --neo4j     # same, from the Neo4j copy
uv run python -m app.services.graph.trace impact --passage reg-x-1024-41.c.1
uv run python -m app.services.graph.trace impact --rule-set income_method:name:version
uv run python -m app.services.graph.trace impact --prompt lm-writer@5
uv run python -m app.services.graph.trace impact --policy-pack <version or hash>
uv run python -m app.services.graph.trace impact --dangling

``why`` reads the case from Postgres and walks it in memory, so it needs no Neo4j. ``impact``
looks across cases, so it reads the Neo4j copy: load the cases first with
``rebuild --all-cases``. Nothing here states, suggests or predicts an outcome: it shows what a
case's results rest on, and what people did with them.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any

from app.services.graph import driver as drv
from app.services.graph import trace_queries as q
from app.services.graph import trace_walk
from app.services.graph.neo4j_links import Runner, SessionRunner
from app.services.graph.rebuild import build_traces

ASKABLE = ("Finding", "Flag", "Calculation", "Waterfall", "TimingItem", "Report")


def describe(label: str, props: dict[str, Any]) -> str:
    keys = ("code", "name", "option", "rule_id", "kind", "feature", "agent", "prompt_id", "status")
    shown = ", ".join(f"{k}={props[k]}" for k in keys if k in props)
    return f"{label} ({shown})" if shown else label


async def why_from_neo4j(runner: Runner, start_id: str, hops: int = 6) -> list[trace_walk.Step]:
    rows = await runner.run(q.why(hops), id=start_id)
    return [trace_walk.Step(r["label"], r["id"], int(r["hops"]), dict(r["props"])) for r in rows]


def print_steps(steps: list[trace_walk.Step]) -> None:
    for s in steps:
        print(f"{'  ' * s.hops}{describe(s.label, s.props)}  {s.id}")


async def _list(case: str) -> int:
    [t] = await build_traces([case])
    for node in t.nodes:
        if node["label"] in ASKABLE:
            print(f"{node['label']:<11} {node['id']}  {describe('', node['props']).strip()}")
    return 0


async def _why(case: str, ident: str, use_neo4j: bool) -> int:
    if use_neo4j:
        steps = await why_from_neo4j(SessionRunner(drv.get_driver()), ident)
        trace = None
    else:
        [trace] = await build_traces([case])
        steps = trace_walk.why(trace, ident)
    if not steps:
        print(f"{ident} is not in the trail of {case}; try `list {case}`", file=sys.stderr)
        return 1
    print_steps(steps)
    reports = trace_walk.reached_reports(steps)
    if trace is not None:
        people = trace_walk.sign_offs(trace, reports)
    else:
        rows = await SessionRunner(drv.get_driver()).run(q.SIGN_OFFS, ids=reports)
        people = [
            {"report_id": r["report_id"], "kind": "SignOff", **p}
            for r in rows
            for p in r["sign_offs"]
            if p.get("id")
        ] + [
            {"report_id": r["report_id"], "kind": "Outcome", **p}
            for r in rows
            for p in r["outcomes"]
            if p.get("id")
        ]
    print("\nWhat people did with the report(s):" if people else "\nNo sign-off recorded yet.")
    for p in people:
        extra = {k: v for k, v in p.items() if k not in ("report_id", "kind", "id", "case_id")}
        print(f"  {p['kind']} {p['id']} on report {p['report_id']}: {extra}")
    return 0


async def _impact(args: argparse.Namespace) -> int:
    runner = SessionRunner(drv.get_driver())
    if args.dangling:
        loaded = await runner.run(q.RULEBOOK_LOADED)
        if not loaded or not loaded[0]["n"]:
            print("The rulebook is not loaded; run `rebuild --rulebook` first.", file=sys.stderr)
            return 1
        rows = await runner.run(q.DANGLING)
        for r in rows:
            print(
                f"{r['passage_id']}: cited in {', '.join(r['cases'])} (via {', '.join(r['via'])})"
            )
        print(f"{len(rows)} cited passage id(s) the rulebook no longer has")
        return 0
    if args.passage:
        rows = await runner.run(q.IMPACT_PASSAGE, id=args.passage)
    elif args.prompt:
        rows = await runner.run(q.IMPACT_PROMPT, prompt=args.prompt)
    elif args.policy_pack:
        rows = await runner.run(q.IMPACT_POLICY_PACK, pack=args.policy_pack)
    else:
        kind, name, version = args.rule_set.split(":", 2)
        rows = await runner.run(q.IMPACT_CONFIG, kind=kind, name=name, version=version)
    for r in rows:
        report = (
            f"report {r['report_kind']} v{r['version']} ({r['status']}), "
            f"{r['sign_offs']} sign-off(s)"
            if r["report_id"]
            else "no report on this run"
        )
        print(f"{r['case_ref']} [{r['pillar']}] via {r['via']} {r['via_id']}: {report}")
    print(f"{len(rows)} row(s)")
    return 0


async def _run(args: argparse.Namespace) -> int:
    try:
        if args.command == "list":
            return await _list(args.case)
        if args.command == "why":
            return await _why(args.case, args.id, args.neo4j)
        if not drv.configured():
            print("NEO4J_URI is not set; impact reads the Neo4j copy", file=sys.stderr)
            return 1
        return await _impact(args)
    finally:
        await drv.close_driver()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="ids you can ask about").add_argument("case")
    why = sub.add_parser("why", help="what an id rests on")
    why.add_argument("case")
    why.add_argument("id")
    why.add_argument("--neo4j", action="store_true", help="read the Neo4j copy, not Postgres")
    impact = sub.add_parser("impact", help="what relied on a passage, rule set, prompt or pack")
    group = impact.add_mutually_exclusive_group(required=True)
    group.add_argument("--passage")
    group.add_argument("--rule-set", help="kind:name:version")
    group.add_argument("--prompt")
    group.add_argument("--policy-pack", help="a pack version or hash")
    group.add_argument("--dangling", action="store_true")
    return asyncio.run(_run(parser.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
