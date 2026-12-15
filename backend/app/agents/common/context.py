"""Context engineering in code: what each agent is shown, inside a budget and safe to embed.

A prompt is only as good as what goes into it, and every part of it is decided here, by code, from
stored results (Feature Design 6.3: agents read stored results only):

* ``fit`` keeps a block inside its budget by cutting at whole lines and saying how many were left
  out, so a long dossier never silently loses the end of a line or pushes a prompt over its limit.
* ``finding_slice`` gives a research agent the one finding it is working on, its flags and the
  figures it points at, not the whole dossier.
* ``render_working_notes`` carries what earlier steps found to later ones as code-rendered lines,
  newest kept, so no model has to remember anything and nothing is invented in between.
* ``render_tool_results`` shows the final structured call what the tools returned.

Everything that came from a document, a guideline or a tool goes through ``clean_text``, so it is
one flat line that cannot close the tag it sits in (CLAUDE.md rule 5). The budgets are settings
(``ContextBudgets`` in ``config/agents.yaml``), never numbers in code (rule 4).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.agents.dossier import Dossier, Fact
from app.agents.findings import CodedFinding
from app.llm.tasks import clean_text

if TYPE_CHECKING:
    from app.agents.tools.base import Executed

CUT = "[cut]"


def fit(text: str, limit: int) -> str:
    """``text`` inside ``limit`` characters: whole lines, then a line saying how many were left
    out. A first line that alone is too long is cut with a marker."""
    if len(text) <= limit:
        return text
    lines = text.split("\n")
    kept, used = 0, 0
    for k in range(1, len(lines)):
        used += len(lines[k - 1]) + (1 if k > 1 else 0)
        if used + 1 + len(_omitted(len(lines) - k)) > limit:
            break
        kept = k
    if kept:
        return "\n".join(lines[:kept]) + "\n" + _omitted(len(lines) - kept)
    if limit >= len(CUT):
        return text[: limit - len(CUT)] + CUT
    return text[:limit]


def _omitted(count: int) -> str:
    return f"[{count} more lines omitted]"


# --- a finding's slice -------------------------------------------------------------------------


def fact_line(fact: Fact) -> str:
    line = f"- {fact.ref} | {fact.label} | {fact.value}"
    if fact.working and fact.working != fact.value:
        line += f" | {fact.working}"
    return clean_text(line)


def finding_slice(dossier: Dossier, finding: CodedFinding) -> str:
    """The finding, its flags and the stored figures it points at (by calculation name), or its
    checklist item. A research agent working on one finding sees this and nothing else."""
    lines = [
        clean_text(
            f"{finding.id} | {finding.draft.priority.value} | {finding.code} | "
            f"{finding.draft.title}"
        )
    ]
    for group in dossier.flags:
        if group.code == finding.code:
            lines += [
                clean_text(f"- flag {group.code} ({group.severity}) | {m}") for m in group.messages
            ]
    named = {
        str(e["name"])
        for e in finding.draft.evidence
        if e.get("type") == "calculation" and e.get("name")
    }
    lines += [fact_line(f) for f in dossier.facts if f.ref.rsplit(".", 1)[-1] in named]
    lines += [fact_line(g) for g in dossier.gaps if g.ref == finding.topic]
    return "\n".join(lines)


# --- working notes -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Note:
    """One line of what a step found: the finding or option it is about, and what was found."""

    key: str
    text: str


def render_working_notes(notes: Sequence[Note], limit: int) -> str:
    """The notes, oldest first. When they do not fit the newest are kept and the first line says
    how many earlier ones were left out."""
    if not notes:
        return "(no notes yet)"
    lines = [clean_text(f"- {n.key}: {n.text}") for n in notes]
    text = "\n".join(lines)
    if len(text) <= limit:
        return text
    used, first = 0, None
    for i in range(len(lines) - 1, -1, -1):
        used += len(lines[i]) + 1
        if used + len(_earlier(i)) > limit:
            break
        first = i
    if first is None:
        return fit(lines[-1], limit)
    if first == 0:
        return "\n".join(lines)
    return _earlier(first) + "\n" + "\n".join(lines[first:])


def _earlier(count: int) -> str:
    return f"[{count} earlier notes omitted]"


# --- tool results ------------------------------------------------------------------------------


def render_tool_results(executed: Sequence[Executed], limit: int) -> str:
    """What the tools returned, one call per entry, for the final structured call to read."""
    if not executed:
        return "(no tool calls)"
    blocks = []
    for done in executed:
        args = ", ".join(f"{k}={json.dumps(v)}" for k, v in done.arguments.items())
        head = clean_text(f"- {done.call.name}({args})")
        if done.error is not None:
            blocks.append(clean_text(f"{head} (failed): {done.error}"))
            continue
        body = [clean_text(line) for line in done.result.content.splitlines() if line.strip()]
        first, rest = (body[0], body[1:]) if body else ("(empty)", [])
        blocks.append("\n".join([f"{head} -> {first}", *(f"  {line}" for line in rest)]))
    return fit("\n".join(blocks), limit)
