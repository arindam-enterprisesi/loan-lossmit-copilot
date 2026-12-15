"""What the Writer and the Critic work from, and the code checks that run on every draft.

``DraftSpec`` is what differs between the reports (the Writer's prompt, model and checks). The code
checks come first and are never overruled by the Critic.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel

from app.agents.common.guardrails import check_draft
from app.agents.config import AgentsConfig
from app.llm.tasks import clean_text


def render_guidance(research_output: dict[str, Any] | None) -> str:
    """What the Researcher found, as the Writer and the Critic read it: passages with their IDs,
    facts to check and, when the research was agentic, the gaps the guidelines do not cover and
    the what-if scenarios (each marked as computed by code, not a stored result)."""
    research_output = research_output or {}
    references = research_output.get("references") or []
    gaps = research_output.get("gaps") or []
    scenarios = research_output.get("what_if") or []
    if not references and not gaps and not scenarios:
        return "(no guidance found)"
    rows = [
        clean_text(
            f"- passage {r['passage_id']} | {r.get('source') or 'source not given'} | "
            f"{r.get('label') or 'label unknown'} | for {', '.join(r['for'])}: {r['summary']}"
        )
        for r in references
    ]
    if references and research_output.get("facts_to_check"):
        rows += [clean_text(f"- fact to check: {f}") for f in research_output["facts_to_check"]]
    rows += [
        clean_text(
            f"- not found in the guidelines searched, for {', '.join(g['findings'])}: {g['text']}"
        )
        for g in gaps
    ]
    rows += [
        clean_text(
            f"- what if {s['label']} (for {', '.join(s['findings'])}; a scenario computed by "
            f"code, not a stored result): {s['explanation']}"
        )
        for s in scenarios
    ]
    return "\n".join(rows)


class PillarCheck(Protocol):
    """The checks only one pillar's draft gets, beside the ones every draft gets."""

    def issues(self, draft: dict[str, Any]) -> list[dict[str, str]]: ...

    def fails(self, sentence: str) -> bool:
        """Whether a sentence of a paragraph still fails, so the guardrails remove it."""
        ...


@dataclass
class DraftSpec:
    """What differs between the two reports: the Writer's prompt, model and checks."""

    task: str
    prompt_id: str
    output_model: type[BaseModel]
    variables: Callable[[str], dict[str, Any]]  # fixes text -> prompt variables
    evidence: str  # what the Critic reads the draft against
    allowed: set[Any]  # numbers the text may contain
    known_refs: set[str] | None = None
    known_findings: set[str] | None = None
    pillar: PillarCheck | None = None


def code_checks(
    spec: DraftSpec, draft: dict[str, Any], config: AgentsConfig
) -> list[dict[str, str]]:
    issues = check_draft(
        draft,
        allowed=spec.allowed,
        extra_words=config.extra_blocked_words,
        known_refs=spec.known_refs,
        known_findings=spec.known_findings,
    )
    if spec.pillar is not None:
        issues += spec.pillar.issues(draft)
    return issues


def fixes_text(verdict: dict[str, Any] | None, issues: list[dict[str, str]]) -> str:
    rows = [f"- {i['where']}: {i['problem']}" for i in issues]
    for fix in (verdict or {}).get("fixes", []):
        rows.append(f"- {fix['where']}: {fix['problem']} Fix: {fix['fix']}")
    return "\n".join(dict.fromkeys(rows)) or "(none)"
