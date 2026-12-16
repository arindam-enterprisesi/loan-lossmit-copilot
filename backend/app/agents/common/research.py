"""The Supervisor's plan and the sub-agents' reports, checked and merged in code (FD 6.5).

Models propose and code disposes. Nothing a model writes about research reaches a report until code
has checked it:

* a plan is cut down to known findings, no repeats and a task limit; an empty or unusable plan is
  replaced by the fixed research questions (``default_plan``);
* a guideline reference survives only if a tool returned its passage in this run, its quotation is
  an exact piece of that passage and every figure in it is the passage's own, so a made-up passage
  ID, quotation or number cannot be cited (rule 2);
* a what-if scenario survives only if its figures are ones the tool returned, with their working,
  and any figure in its explanation is the tool's or a stored result (rule 1).

Whatever is removed is listed with the reason, never silently dropped. Everything here is plain
code on plain data, so the state the graph carries stays plain data too.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from langchain_core.messages import AnyMessage, ToolMessage

from app.agents.common.classic import Question
from app.agents.common.context import Note
from app.agents.tools.output import ToolOutput
from app.llm.checks import check_figures, decision_words, normalise, numbers_in
from app.llm.tasks import clean_text
from app.prompts.schemas.research import GuidelineResearchNote, SupervisorDecision, WhatIfNote
from app.rag.store import RagStore

GUIDELINE = "guideline_researcher"
WHATIF = "whatif_analyst"
# The agents whose tasks look for passages: what a gap and a question are counted over.
SEARCHERS: tuple[str, ...] = (GUIDELINE,)
WHATIF_TOOLS = ("what_if", "rules_what_if", "loan_what_if")
MAX_ASK_CHARS = 300

Task = dict[str, Any]  # {"findings": ["F1"], "agent": GUIDELINE | WHATIF, "ask": "..."}
Removed = dict[str, str]  # {"where": "references[p.1]", "reason": "..."}


@dataclass(frozen=True)
class Executed:
    """One tool call of an agent run, read back from its conversation: the tool's name and what it
    returned (None when the call failed or was refused). The checks below read these, never the
    model's own account of what a tool said."""

    name: str
    output: ToolOutput | None


def executed_calls(messages: Sequence[AnyMessage]) -> list[Executed]:
    """The tool calls of a run, in order, from ``AgentResult.messages``. The middleware puts the
    tool's ``ToolOutput`` on the ``ToolMessage`` as its artifact."""
    return [
        Executed(
            m.name or "",
            m.artifact if m.status != "error" and isinstance(m.artifact, ToolOutput) else None,
        )
        for m in messages
        if isinstance(m, ToolMessage)
    ]


# --- the plan ----------------------------------------------------------------------------------


def default_plan(questions: Sequence[Question]) -> list[Task]:
    """The fixed research questions as guideline tasks: what runs if the Supervisor cannot plan."""
    return [
        {"findings": q.key.split(","), "agent": GUIDELINE, "ask": q.question} for q in questions
    ]


def validate_plan(
    decision: SupervisorDecision,
    *,
    known: Collection[str],
    limit: int,
    only: Collection[str] | None = None,
) -> tuple[list[Task], list[str]]:
    """The Supervisor's tasks that are usable, and why the others are not.

    ``only`` limits a follow-up to the findings that still have a gap."""
    tasks: list[Task] = []
    dropped: list[str] = []
    seen: set[tuple[str, str]] = set()
    overflow = False
    for number, item in enumerate(decision.tasks, start=1):
        findings = [
            f for f in dict.fromkeys(item.findings) if f in known and (only is None or f in only)
        ]
        ask = clean_text(item.ask)
        if not findings:
            dropped.append(f"no known finding in task {number}")
        elif not ask:
            dropped.append(f"task {number} has no ask")
        elif len(ask) > MAX_ASK_CHARS:
            dropped.append(f"task {number}: the ask is over {MAX_ASK_CHARS} characters")
        elif (item.agent, ask.lower()) in seen:
            dropped.append(f"task {number} repeats an earlier task")
        elif len(tasks) >= limit:
            overflow = True
        else:
            seen.add((item.agent, ask.lower()))
            tasks.append({"findings": findings, "agent": item.agent, "ask": ask})
    if overflow:
        dropped.append(f"over the limit of {limit} tasks")
    return tasks, dropped


def find_gaps(
    results: Sequence[dict[str, Any]], searchers: Collection[str] = SEARCHERS
) -> list[str]:
    """Findings that a research task covered and no successful research task has a reference
    for. A what-if task never makes a gap: it is not looking for a passage."""
    scope: list[str] = []
    supported: set[str] = set()
    for result in results:
        task = result["task"]
        if task["agent"] not in searchers:
            continue
        scope += [f for f in task["findings"] if f not in scope]
        if result["ok"] and result["output"]["references"]:
            supported.update(task["findings"])
    return [f for f in scope if f not in supported]


# --- a guideline researcher's report -----------------------------------------------------------


def validate_guideline_note(
    note: GuidelineResearchNote, *, retrieved: Collection[str], store: RagStore
) -> tuple[dict[str, Any], list[Removed]]:
    """The report with only what checks out: references to passages a tool returned, quotations
    that are in them and figures that are theirs."""
    removed: list[Removed] = []
    references: list[dict[str, Any]] = []
    cited: set[str] = set()
    for ref in note.references:
        where = f"references[{ref.passage_id}]"
        passage = store.passage(ref.passage_id)
        summary = clean_text(ref.summary)
        quote = clean_text(ref.quote) if ref.quote and ref.quote.strip() else None
        reason = None
        if ref.passage_id not in retrieved:
            reason = "cites a passage no tool returned"
        elif passage is None:
            reason = "no such passage"
        elif not summary:
            reason = "empty summary"
        elif decision_words(summary):
            reason = "decision wording"
        elif quote is not None and len(quote) > store.config.max_quote_chars:
            reason = "quotation too long"
        elif quote is not None and normalise(quote) not in normalise(passage.text):
            reason = "quotation is not in the cited passage"
        elif unverified := check_figures(summary, numbers_in(passage.heading, passage.text)):
            reason = "a figure is not in the passage: " + ", ".join(unverified)
        elif ref.passage_id in cited:
            reason = "passage cited twice"
        if reason is not None:
            removed.append({"where": where, "reason": reason})
            continue
        cited.add(ref.passage_id)
        references.append({"passage_id": ref.passage_id, "summary": summary, "quote": quote})
    facts = _clean_lines(note.facts_to_check, "facts_to_check", removed)
    gaps = _clean_lines(note.gaps, "gaps", removed)
    return {"references": references, "facts_to_check": facts, "gaps": gaps}, removed


def without_unknown_figures(
    checked: dict[str, Any], removed: list[Removed], known: Collection[Decimal]
) -> None:
    """Drop a researcher's own line that carries a figure it was not given. What these lines say
    reaches the Writer, which may then repeat their figures."""
    for name in ("facts_to_check", "gaps"):
        lines = checked[name]
        checked[name] = [line for line in lines if not check_figures(line, known)]
        dropped = len(lines) - len(checked[name])
        removed += [{"where": name, "reason": "a figure that was not given"}] * dropped


def _clean_lines(lines: Sequence[str], name: str, removed: list[Removed]) -> list[str]:
    kept = []
    for index, line in enumerate(lines):
        text = clean_text(line)
        if not text:
            continue
        if decision_words(text):
            removed.append({"where": f"{name}[{index}]", "reason": "decision wording"})
            continue
        kept.append(text)
    return kept


# --- a what-if analyst's report ----------------------------------------------------------------


_BRACKETED_REFS = re.compile(r"\s*\((?:what_if\.[\w.]+[,;\s]*)+\)")
_REF_PREFIX = re.compile(r"\bwhat_if\.\d+\.")
_CODE_WORD = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b")
_STATUS_CODE = re.compile(r"\b(?:not_met|not_reached|not_evaluable)\b")


def _spaced(match: re.Match[str]) -> str:
    return match[0].replace("_", " ")


def _plain_words(text: str) -> str:
    """A scenario's sentence without refs, and with codes such as ``not_met`` written as words.
    The refs stay with the scenario's figures."""
    return _CODE_WORD.sub(_spaced, _REF_PREFIX.sub("", _BRACKETED_REFS.sub("", text)))


def _shown_figure(ref: str, figure: dict[str, str]) -> dict[str, str]:
    value, working = figure["value"], figure["working"]
    if figure.get("unit") == "status":
        value, working = _STATUS_CODE.sub(_spaced, value), _STATUS_CODE.sub(_spaced, working)
    return {"ref": ref, "value": value, "working": working}


def with_open_checks(scenarios: list[dict[str, Any]], executed: Sequence[Executed]) -> None:
    """Add to each scenario the checks still not within on its terms, whether or not the analyst
    cited them: a lower ratio must not read as if nothing else were left to look at."""
    results = {d.output.data["scenario"]: d.output.data["figures"] for d in executed if d.output}
    for scenario in scenarios:
        cited = [f["ref"] for f in scenario["figures"]]
        for number, figures in results.items():
            ref = f"what_if.{number}.checks_not_within"
            if ref not in cited and any(r.startswith(f"what_if.{number}.") for r in cited):
                scenario["figures"].append(_shown_figure(ref, figures["checks_not_within"]))


def validate_whatif_note(
    note: WhatIfNote, *, executed: Sequence[Executed], allowed: Collection[Decimal]
) -> tuple[list[dict[str, Any]], list[Removed]]:
    """The scenarios whose figures are the tool's. ``allowed`` is every figure the explanation may
    contain: the numbers the tool computed and the stored results."""
    returned: dict[str, dict[str, str]] = {}
    others: set[str] = set()  # refs the other tools returned: real, but not a scenario's result
    could_not_try = False
    for done in executed:
        if done.name not in WHATIF_TOOLS:
            others.update(done.output.evidence_refs if done.output else ())
            continue
        if done.output is None:
            could_not_try = True
            continue
        number = done.output.data["scenario"]
        for name, figure in done.output.data["figures"].items():
            returned[f"what_if.{number}.{name}"] = figure
    scenarios: list[dict[str, Any]] = []
    removed: list[Removed] = []
    for index, item in enumerate(note.scenarios):
        where = f"scenarios[{index}]"
        explanation = _plain_words(clean_text(item.explanation))
        reason = None
        cited = [ref for ref in dict.fromkeys(item.figure_refs) if ref in returned]
        unknown = [
            ref
            for ref in dict.fromkeys(item.figure_refs)
            if ref not in returned and (ref.startswith("what_if.") or ref not in others)
        ]
        if unknown:
            reason = "cites a figure no tool call returned"
        elif not cited and not could_not_try:
            reason = (
                "cites no what-if result"
                if returned
                else "the rules were not run for this scenario"
            )
        elif decision_words(explanation) or decision_words(item.label):
            reason = "decision wording"
        elif unverified := check_figures(explanation, allowed):
            reason = "a figure is not the tool's: " + ", ".join(unverified)
        elif not explanation:
            reason = "empty explanation"
        if reason is not None:
            entry = {"where": where, "reason": reason}
            if unknown:  # kept so a wrong reference can be traced
                entry["refs"] = clean_text(", ".join(unknown))[:200]
            removed.append(entry)
            continue
        scenarios.append(
            {
                "label": _plain_words(clean_text(item.label)) or "scenario",
                "explanation": explanation,
                "figures": [_shown_figure(ref, returned[ref]) for ref in cited],
            }
        )
    return scenarios, removed


# --- putting the reports together --------------------------------------------------------------


def merge_research(
    results: Sequence[dict[str, Any]], store: RagStore, searchers: Collection[str] = SEARCHERS
) -> dict[str, Any]:
    """One research report from every task's result, in the shape the Writer and the report use:
    ``references`` by passage with the findings each is for, plus the facts to check, the gaps,
    the what-if scenarios, what was removed and which tasks failed."""
    references: dict[str, dict[str, Any]] = {}
    questions: list[dict[str, str]] = []
    facts: list[str] = []
    gaps: list[dict[str, Any]] = []
    what_if: list[dict[str, Any]] = []
    removed: list[Removed] = []
    failed: list[str] = []
    for result in results:
        task = result["task"]
        if task["agent"] in searchers:
            questions.append({"key": ",".join(task["findings"]), "question": task["ask"]})
        if not result["ok"]:
            failed.append(result["label"])
            continue
        output = result["output"]
        removed += output.get("removed", [])
        for ref in output.get("references", []):
            entry = references.get(ref["passage_id"])
            if entry is None:
                entry = _reference_entry(store, ref["passage_id"])
                if entry is None:
                    continue
                references[ref["passage_id"]] = entry
            if ref["summary"] not in entry["summary"]:
                entry["summary"] = f"{entry['summary']} {ref['summary']}".strip()
            entry["for"] += [f for f in task["findings"] if f not in entry["for"]]
        facts += [f for f in output.get("facts_to_check", []) if f not in facts]
        gaps += [{"findings": task["findings"], "text": g} for g in output.get("gaps", [])]
        what_if += [{"findings": task["findings"], **s} for s in output.get("scenarios", [])]
    return {
        "questions": questions,
        "references": list(references.values()),
        "facts_to_check": facts,
        "what_if": what_if,
        "gaps": gaps,
        "removed": removed,
        "failed": failed,
    }


def _reference_entry(store: RagStore, passage_id: str) -> dict[str, Any] | None:
    passage = store.raw(passage_id)
    if passage is None:
        return None
    source = store.source(passage.source_id)
    return {
        "passage_id": passage_id,
        "summary": "",
        "for": [],
        "label": source.label,
        "source": f"{source.title}, section {passage.section} {passage.heading}",
    }


def research_record(research_output: dict[str, Any] | None) -> dict[str, Any]:
    """What the agentic research did, for the report's guardrail results: the plan it ran, what the
    checks removed, and what was not found. Nothing for the classic Researcher."""
    if not research_output or "plan" not in research_output:
        return {}
    keys = ("plan", "removed", "gaps", "failed")
    return {"research": {key: research_output[key] for key in keys}}


# --- what earlier rounds found, for the Supervisor ----------------------------------------------


def working_notes(results: Sequence[dict[str, Any]], gaps: Sequence[str]) -> list[Note]:
    """One line per task done and per finding still without a supporting passage: what the
    Supervisor reads before deciding on a follow-up. Code renders them; no model remembers."""
    notes: list[Note] = []
    for result in results:
        task = result["task"]
        key = ",".join(task["findings"])
        if not result["ok"]:
            notes.append(Note(key, f"{task['agent']} failed on: {task['ask']}"))
        elif task["agent"] == GUIDELINE:
            found = len(result["output"]["references"])
            notes.append(
                Note(key, f"searched the guidelines for: {task['ask']} -> {found} passages")
            )
        else:
            tried = len(result["output"]["scenarios"])
            notes.append(Note(key, f"tried what-if: {task['ask']} -> {tried} scenarios"))
    notes += [Note(finding, "no supporting passage found yet") for finding in gaps]
    return notes
