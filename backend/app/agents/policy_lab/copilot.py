"""The policy lab chat: the staff chat's loop and checks, with the lab's own read-only look-ups.

Figures are returned exactly as an answer would print them. Nothing is created or changed; a
tested change comes back as something a person may open as a challenger.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import chat
from app.db.enums import PolicyAiUse, PolicyDatasetSource, PolicyWorkStatus
from app.db.models import PolicyAiRun
from app.llm import tracing
from app.llm.gateway import Gateway
from app.services import personal_loan
from app.services.credit_policy import library
from app.services.policy_lab import analysis, engine, report, service, variants

TASK = "policy_chat"
PROMPT = "policy-chat@1"
LIST_LIMIT = 15
UNSEEN = "The person cannot see this list. Write the references in the answer."
GROUP_RATES = {
    "clear": "no_exceptions_rate",
    "review": "review_rate",
    "exception": "exception_rate",
    "outside": "outside_rate",
    "cannot_check": "cannot_check_rate",
}


class NoArguments(BaseModel):
    pass


class ProposedValue(BaseModel):
    parameter_id: str = Field(description="For example POL-DSR-EXCEPTION. Get IDs from get_policy.")
    value: str = Field(description="The new value as a number; 42% is 0.42.")


class TestChange(BaseModel):
    changes: list[ProposedValue] = Field(min_length=1, max_length=6)


class ListApplications(BaseModel):
    show: Literal["blocked_only_by", "newly_within", "no_longer_within"]
    rule_id: str | None = Field(default=None, description="For blocked_only_by, such as R-DSR.")


class Explain(BaseModel):
    reference: str = Field(description="An application reference such as SYN-00012.")


def _rules(ids: Any) -> list[dict[str, str]]:
    """Real rule IDs in the form the check on the words accepts, so an answer may cite them."""
    return [{"id": i, "title": analysis.RULES[i][0]} for i in ids if i in analysis.RULES]


class Lab:
    """One question's view of the selected dataset and backtest."""

    def __init__(self, dataset_id: uuid.UUID, backtest_id: uuid.UUID | None) -> None:
        self.dataset_id, self.backtest_id = dataset_id, backtest_id
        self._comparison: engine.Comparison | None = None
        self.tested: list[list[dict[str, str]]] = []

    async def comparison(self, session: AsyncSession) -> engine.Comparison:
        if self._comparison is None:
            await service.ready_dataset(session, self.dataset_id)
            pack = await service.remember_champion(session)
            _, records = await service.load_records(session, self.dataset_id)
            self._comparison = await asyncio.to_thread(engine.Comparison, pack, records)
        return self._comparison

    async def get_policy(self, session: AsyncSession, args: NoArguments) -> dict[str, Any]:
        view = await service.policy_view(session)
        entries = library(service.today())
        return {
            "note": "Illustrative demo values.",
            "rules": _rules(analysis.RULES),
            "values": [
                {
                    "id": p["id"],
                    "what": p["meaning"],
                    "may_be_tested": p["changeable"],
                    "class": p["class"].replace("_", " "),
                    "rule": p["rule_id"],
                }
                for p in view["parameters"]
            ],
            "clauses": [
                {"id": key, "title": entry["title"], "lines": entry["lines"]}
                for key, entry in entries.items()
                if key.startswith("v0.9")
            ],
        }

    async def dataset_summary(self, session: AsyncSession, args: NoArguments) -> dict[str, Any]:
        data = await service.dataset(session, self.dataset_id)
        summary = (await self.comparison(session)).champion_summary()
        groups = summary["groups"]
        return {
            "dataset": data.name,
            "synthetic": data.source.value == "synthetic",
            "applications": summary["applications"],
            "results_today": {engine.GROUP_LABELS[g]: count for g, count in groups.items()},
            "shares_today": {
                engine.GROUP_LABELS[g]: report.shown(summary[rate]["value"], "ratio")
                for g, rate in GROUP_RATES.items()
            },
            "within_limits_applications": groups.get("clear", 0) + groups.get("review", 0),
            "within_limits": report.shown(summary["within_rate"]["value"], "ratio"),
            "observed_bad_rate": report.shown(
                summary["risk"]["observed_bad_rate"]["value"], "ratio"
            ),
        }

    async def analysis_findings(self, session: AsyncSession, args: NoArguments) -> dict[str, Any]:
        found = analysis.analyse(await self.comparison(session), service.today())
        return {
            "findings": [
                {
                    "id": f["id"],
                    "text": f["text"],
                    "share": report.shown(f["share"], "ratio"),
                    "rules": _rules(f["rule_ids"]),
                }
                for f in found["findings"]
            ],
            "consistency": [n["text"] for n in found["consistency"]],
        }

    async def test_change(self, session: AsyncSession, args: TestChange) -> dict[str, Any]:
        comparison = await self.comparison(session)
        try:
            changes = variants.parse_changes([c.model_dump() for c in args.changes])
            variant = variants.apply_changes(comparison.champion, changes, service.today())
        except variants.ChangeError as exc:
            return {"refused": str(exc)}
        _, result = await asyncio.to_thread(comparison.challenge, variant)
        self.tested.append([c.to_json() for c in changes])
        return {
            "changes": [
                {
                    "id": c["parameter_id"],
                    "name": c["name"],
                    "from": c["from"],
                    "to": c["to"],
                    "regional_policy": c["regional"],
                }
                for c in variants.describe(comparison.champion, changes)
            ],
            **_compared(comparison.champion_summary(), result),
        }

    async def compare_run(self, session: AsyncSession, args: NoArguments) -> dict[str, Any]:
        if self.backtest_id is None:
            return {"note": "No backtest is selected."}
        run = await service.backtest(session, self.backtest_id)
        return {
            "challengers": [
                {
                    "name": s["name"],
                    "changes": [
                        {"id": c["parameter_id"], "from": c["from"], "to": c["to"]}
                        for c in s["changes"]
                    ],
                    **_compared(run.summary["champion"], s["result"]),
                }
                for s in run.summary["scenarios"]
            ]
        }

    async def list_applications(
        self, session: AsyncSession, args: ListApplications
    ) -> dict[str, Any]:
        if args.show == "blocked_only_by":
            comparison = await self.comparison(session)
            found = [
                record
                for record, row in zip(comparison.records, comparison.rows, strict=True)
                if row.reasons == (args.rule_id,)
            ]
            return {
                "note": UNSEEN,
                "rules": _rules([args.rule_id]),
                "total": len(found),
                "shown": min(len(found), LIST_LIMIT),
                "applications": [
                    {
                        "reference": r.reference,
                        "amount": str(r.inputs.amount),
                        "term_months": r.inputs.term_months,
                        "recorded_outcome": (r.outcome or "none").replace("_", " "),
                    }
                    for r in found[:LIST_LIMIT]
                ],
            }
        if self.backtest_id is None:
            return {"note": "No backtest is selected, so nothing has moved."}
        listed = await service.backtest_applications(
            session, self.backtest_id, show=args.show, limit=LIST_LIMIT
        )
        return {
            "note": UNSEEN,
            "total": listed["total"],
            "shown": len(listed["items"]),
            "applications": [
                {k: i[k] for k in ("reference", "amount", "term_months")} for i in listed["items"]
            ],
        }

    async def explain_application(self, session: AsyncSession, args: Explain) -> dict[str, Any]:
        comparison = await self.comparison(session)
        wanted = args.reference.strip().upper()
        for record, row in zip(comparison.records, comparison.rows, strict=True):
            if record.reference.upper() != wanted:
                continue
            result = personal_loan.evaluate(comparison.champion, record.inputs)
            return {
                "reference": record.reference,
                "result_today": engine.GROUP_LABELS[row.group],
                "rules_not_within": [
                    {"id": r.rule_id, "title": r.title, "detail": r.detail, "clause": r.clause}
                    for r in result.results
                    if r.status != "within"
                ],
                "mandatory_checks": [engine.GATE_TITLES[g] for g in engine.gate(record)],
            }
        return {"found": False, "reference": args.reference}

    async def tested_suggestions(self, session: AsyncSession, args: NoArguments) -> dict[str, Any]:
        run = await session.scalar(
            sa.select(PolicyAiRun)
            .where(
                PolicyAiRun.use == PolicyAiUse.ADVISOR,
                PolicyAiRun.subject_id == self.dataset_id,
                PolicyAiRun.status == PolicyWorkStatus.DONE,
            )
            .order_by(PolicyAiRun.created_at.desc())
            .limit(1)
        )
        if run is None:
            return {"note": "No suggestions have been made for this dataset yet."}
        search = run.output["search"]
        return {
            "today": {
                "within_limits": report.shown(search["today"]["within_rate"], "ratio"),
                "estimated_bad_rate": report.shown(search["today"]["estimated_bad_rate"], "ratio"),
            },
            "candidates": [
                {
                    "id": c["id"],
                    "passes_every_guard": c["passes"],
                    "guards_not_passed": [
                        g["title"] for g in c["guards"] if g["state"] not in engine.PASSING
                    ],
                    "changes": [
                        {"id": x["parameter_id"], "from": x["from"], "to": x["to"]}
                        for x in c["changes"]
                    ],
                    "newly_within": c["newly_within"],
                    "no_longer_within": c["no_longer_within"],
                    "within_limits": report.shown(c["within_rate"], "ratio"),
                    "estimated_bad_rate": report.shown(c["estimated_bad_rate"], "ratio"),
                    "checked_on_later_period": c.get("later"),
                }
                for c in search["candidates"]
            ],
        }

    def tools(self) -> chat.Tools:
        return {
            "get_policy": (
                "Every policy value with its ID and meaning, and the quoted clauses.",
                NoArguments,
                self.get_policy,
            ),
            "dataset_summary": (
                "The selected past applications and today's results on them: how many and what "
                "share are within limits, for review, need an exception or are outside policy, "
                "and the observed bad rate.",
                NoArguments,
                self.dataset_summary,
            ),
            "analysis_findings": (
                "Where today's rules stop applications, with finding IDs.",
                NoArguments,
                self.analysis_findings,
            ),
            "test_change": (
                "Test new values on the past applications, against today's policy.",
                TestChange,
                self.test_change,
            ),
            "compare_run": (
                "The proposed policy on screen (the selected backtest) against today's.",
                NoArguments,
                self.compare_run,
            ),
            "list_applications": (
                "Applications blocked only by one rule, or moved by the backtest.",
                ListApplications,
                self.list_applications,
            ),
            "explain_application": (
                "Why one application has its result today.",
                Explain,
                self.explain_application,
            ),
            "tested_suggestions": (
                "Changes the optimiser already made and tested.",
                NoArguments,
                self.tested_suggestions,
            ),
        }

    async def citations(self, session: AsyncSession, answer: chat.Answer) -> list[dict[str, Any]]:
        entries = library(service.today())
        findings = {
            f["id"]: f["text"]
            for name, _, output in answer.calls
            if name == "analysis_findings"
            for f in output.get("findings", [])
        }
        citations: list[dict[str, Any]] = []
        for ref in chat.cited(answer.text):
            if ref in entries:
                citations.append({"type": "policy", "id": ref, **entries[ref]})
            elif ref in findings:
                citations.append({"type": "finding", "id": ref, "title": findings[ref]})
        citations += [{"type": "challenger", "changes": changes} for changes in self.tested[-2:]]
        return citations


def _compared(today: dict[str, Any], tested: dict[str, Any]) -> dict[str, Any]:
    return {
        "figures": [
            {"measure": m["label"], "today": m["today"], "tested": m["proposed"]}
            for m in report.metric_rows(today, tested)
        ],
        "guards": [
            {"guard": g["title"], "result": report.GUARD_WORDS[g["state"]]}
            for g in tested["guards"]
        ],
    }


async def ask(
    session: AsyncSession,
    question: str,
    earlier: str,
    dataset_id: uuid.UUID,
    backtest_id: uuid.UUID | None,
    *,
    gateway: Gateway | None = None,
) -> chat.Answer:
    lab = Lab(dataset_id, backtest_id)
    data = await service.dataset(session, dataset_id)
    # The look-ups can return single applications. Only synthetic ones may be traced.
    guard = (
        contextlib.nullcontext()
        if data.source == PolicyDatasetSource.SYNTHETIC
        else tracing.untraced()
    )
    with guard:
        answer = await chat.ask(
            session,
            question,
            earlier,
            gateway=gateway,
            tools=lab.tools(),
            task=TASK,
            prompt=PROMPT,
            cite=lab.citations,
        )
    # The panel shows plain text, so bold marks would be printed as they are.
    answer.text = answer.text.replace("**", "")
    return answer
