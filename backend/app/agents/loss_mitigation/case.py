"""The loss mitigation items, the Supervisor's task checks and the researchers' reports, in code
(research R8).

Code lists the items there are to look up: one per option the rules reached, and one per
Regulation X topic the case's facts raise (``config/lm_pipeline.yaml``). The Supervisor's tools may
only take items from that list. A task is cut down to what is usable (``validate_lm_plan``, which
the sub-agent tools run on each task they are given), and with no usable task the fixed tasks run
(``default_lm_plan``). A task carries its item IDs under ``findings``, the key it uses for both
pillars.

Checking a researcher's note and merging the notes is the same code as underwriting's
(``app.agents.common.research``), with both loss mitigation researchers counted as looking for
passages.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.agents.common.context import Note
from app.agents.common.research import (
    GUIDELINE,
    MAX_ASK_CHARS,
    WHATIF,
    Task,
    find_gaps,
    merge_research,
)
from app.agents.loss_mitigation.final_wording import suggests_change
from app.db.enums import WaterfallStatus
from app.llm.checks import decision_words
from app.llm.tasks import clean_text
from app.prompts.schemas.research import LmSupervisorDecision
from app.rag.store import RagStore
from app.services.lm_pipeline_config import RegulationTopic, get_pipeline_config

__all__ = [
    "GUIDELINE",
    "REGULATION",
    "SEARCHERS",
    "WHATIF",
    "Item",
    "LmCase",
    "build_items",
    "default_lm_plan",
    "find_lm_gaps",
    "lm_working_notes",
    "merge_lm_research",
    "render_items",
    "rule_references",
    "validate_lm_plan",
    "with_rule_references",
]

REGULATION = "regulation_researcher"
SEARCHERS = (GUIDELINE, REGULATION)
OPTION, TOPIC = "option", "topic"
# The kind of item each agent may be given.
COVERS = {GUIDELINE: OPTION, WHATIF: OPTION, REGULATION: TOPIC}


@dataclass(frozen=True)
class Item:
    id: str  # "option:<option>" or "topic:<topic id>"
    kind: str  # OPTION or TOPIC
    key: str  # the option or the topic ID
    detail: str  # what the Supervisor reads about it
    question: str  # what the default task asks


@dataclass(frozen=True)
class LmCase:
    """What code derived about the case for its research agents: the items and the keys their
    skills are chosen by."""

    items: tuple[Item, ...]
    completeness: str  # the newest checklist's outcome: complete, incomplete or needs_review

    def reached(self, ids: Sequence[str]) -> list[str]:
        """The options among these item IDs; only reached options are items."""
        return [i.key for i in self.items if i.id in ids and i.kind == OPTION]


def _name(option: str) -> str:
    return option.replace("_", " ")


def _applies(when: str, completeness: str, months_delinquent: Decimal | None) -> bool:
    if when == "incomplete":
        return completeness != "complete"
    if when == "delinquent":
        return months_delinquent is not None and months_delinquent > 0
    return True


def build_items(
    statuses: Sequence[tuple[str, str]],
    topics: Sequence[RegulationTopic],
    completeness: str,
    months_delinquent: Decimal | None,
) -> list[Item]:
    """The items in a fixed order: the reached options in waterfall order, then the topics that
    apply. ``statuses`` is (option, status) in waterfall order."""
    items = [
        Item(
            f"{OPTION}:{option}",
            OPTION,
            option,
            f"status {status}",
            f"What does the investor guide say about the {_name(option)} option?",
        )
        for option, status in statuses
        if status != WaterfallStatus.NOT_REACHED.value
    ]
    items += [
        Item(f"{TOPIC}:{t.id}", TOPIC, t.id, t.question, t.question)
        for t in topics
        if _applies(t.when, completeness, months_delinquent)
    ]
    return items


def render_items(items: Sequence[Item], only: Collection[str] | None = None) -> str:
    who = {
        OPTION: "investor guide researcher or what-if analyst",
        TOPIC: "Regulation X researcher",
    }
    rows = [
        clean_text(f"- {i.id} | {who[i.kind]} | {i.detail}")
        for i in items
        if only is None or i.id in only
    ]
    return "\n".join(rows) or "(none)"


def default_lm_plan(items: Sequence[Item]) -> list[Task]:
    """What runs if the Supervisor cannot plan: one research task per item. No what-if."""
    return [
        {
            "findings": [i.id],
            "agent": GUIDELINE if i.kind == OPTION else REGULATION,
            "ask": i.question,
            "change": None,
        }
        for i in items
    ]


def validate_lm_plan(
    decision: LmSupervisorDecision,
    items: Sequence[Item],
    *,
    limit: int,
    only: Collection[str] | None = None,
) -> tuple[list[Task], list[str]]:
    """The Supervisor's tasks that are usable, and why the others are not.

    ``only`` limits a follow-up to the items that still have a gap."""
    kinds = {i.id: i.kind for i in items if only is None or i.id in only}
    tasks: list[Task] = []
    dropped: list[str] = []
    seen: set[tuple[str, str, str | None]] = set()
    overflow = False
    for number, item in enumerate(decision.tasks, start=1):
        covered = [i for i in dict.fromkeys(item.items) if kinds.get(i) == COVERS[item.agent]]
        ask = clean_text(item.ask)
        replaced = bool(covered and ask) and (
            bool(decision_words(ask))
            or suggests_change(ask, get_pipeline_config().config.change_suggestions)
        )
        if replaced:
            ask = next(i.question for i in items if i.id == covered[0])
        change = item.change if item.agent == WHATIF else None
        key = (item.agent, ask.lower(), change)
        if not covered:
            dropped.append(f"task {number} names no item its agent covers")
        elif not ask:
            dropped.append(f"task {number} has no ask")
        elif len(ask) > MAX_ASK_CHARS:
            dropped.append(f"task {number}: the ask is over {MAX_ASK_CHARS} characters")
        elif item.agent == WHATIF and change is None:
            dropped.append(f"task {number} does not say what to change")
        elif key in seen:
            dropped.append(f"task {number} repeats an earlier task")
        elif len(tasks) >= limit:
            overflow = True
        else:
            seen.add(key)
            tasks.append({"findings": covered, "agent": item.agent, "ask": ask, "change": change})
            if replaced:
                dropped.append(f"task {number}: its ask was replaced by the standard question")
    if overflow:
        dropped.append(f"over the limit of {limit} tasks")
    return tasks, dropped


def find_lm_gaps(results: Sequence[dict[str, Any]]) -> list[str]:
    """Items a researcher was asked about and no successful task found a passage for."""
    return find_gaps(results, SEARCHERS)


def merge_lm_research(results: Sequence[dict[str, Any]], store: RagStore) -> dict[str, Any]:
    return merge_research(results, store, SEARCHERS)


def rule_references(store: RagStore, passage_ids: list[str]) -> list[dict[str, Any]]:
    out = []
    for pid in passage_ids:
        passage = store.passage(pid)
        if passage is not None:
            out.append(
                {
                    "passage_id": pid,
                    "summary": f"{passage.heading}: {passage.text}",
                    "for": ["waterfall"],
                    "label": passage.label,
                    "source": f"{passage.source_title}, {passage.heading}",
                }
            )
    return out


def with_rule_references(
    found: dict[str, Any], store: RagStore, passage_ids: list[str]
) -> dict[str, Any]:
    """The research with the passages the reached options' conditions cite, which code reads from
    the guideline index in this run, ahead of what the researchers found."""
    references = {r["passage_id"]: r for r in rule_references(store, passage_ids)}
    for ref in found["references"]:
        held = references.get(ref["passage_id"])
        if held is None:
            references[ref["passage_id"]] = ref
        else:
            held["for"] = list(dict.fromkeys([*held["for"], *ref["for"]]))
    return {**found, "references": list(references.values())}


def lm_working_notes(results: Sequence[dict[str, Any]], gaps: Sequence[str]) -> list[Note]:
    """One line per task done and per item still without a passage, for a follow-up."""
    searched = {GUIDELINE: "the investor guide", REGULATION: "Regulation X"}
    notes: list[Note] = []
    for result in results:
        task = result["task"]
        key = ",".join(task["findings"])
        if not result["ok"]:
            notes.append(Note(key, f"{task['agent']} failed on: {task['ask']}"))
        elif task["agent"] in searched:
            found = len(result["output"]["references"])
            where = searched[task["agent"]]
            notes.append(Note(key, f"searched {where} for: {task['ask']} -> {found} passages"))
        else:
            tried = len(result["output"]["scenarios"])
            notes.append(Note(key, f"tried what-if: {task['ask']} -> {tried} scenarios"))
    notes += [Note(item, "no supporting passage found yet") for item in gaps]
    return notes
