"""Three straight steps: read a document, advise on candidates, write a report narrative.

Each call goes through the gateway and its words are then checked in code: a sentence with a
figure that was not given, or with decision wording, is removed.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.agents.chat import cleaned, problems
from app.llm.checks import verify_quotes
from app.llm.gateway import Gateway, GatewayResult
from app.llm.tasks import DocumentLine, clean_text, format_numbered_lines
from app.prompts.schemas.policy_lab import (
    Advice,
    Narrative,
    NarrativeReview,
    PolicyStatements,
)
from app.services.policy_lab.engine import PASSING
from app.services.policy_lab.report import shown

READER = ("policy_reader", "policy-reader@2")
ADVISOR = ("policy_advisor", "policy-advisor@1")
WRITER = ("policy_writer", "policy-writer@1")
CRITIC = ("policy_critic", "policy-critic@1")
PAGES_PER_CALL = 4


@dataclass
class Usage:
    """What the model calls cost and what the code removed, for the AI run log."""

    model: str | None = None
    prompt_id: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    failures: list[str] = field(default_factory=list)

    def add(self, result: GatewayResult[Any]) -> None:
        self.model = result.model
        self.prompt_id = result.prompt_id
        self.input_tokens += result.input_tokens
        self.output_tokens += result.output_tokens

    def checked(self, text: str, evidence: str) -> str:
        wrong = problems(text, evidence)
        if not wrong:
            return text.strip()
        self.failures += wrong
        return cleaned(text, evidence)


# --- reading a policy document -------------------------------------------------------------------


async def read_policy(
    lines: Sequence[dict[str, Any]], keys: dict[str, str], gateway: Gateway, usage: Usage
) -> list[dict[str, Any]]:
    """Statements from every page, each marked with whether its quote is really on its lines."""
    pages = sorted({line["page"] for line in lines})
    listed = "\n".join(f"- {key}: {meaning}" for key, meaning in keys.items())
    found: list[dict[str, Any]] = []
    for start in range(0, len(pages), PAGES_PER_CALL):
        batch = set(pages[start : start + PAGES_PER_CALL])
        chosen = [
            DocumentLine(line["page"], line["line"], line["text"])
            for line in lines
            if line["page"] in batch
        ]
        result = await gateway.run(
            *READER,
            {"keys": listed, "lines": format_numbered_lines(chosen)},
            PolicyStatements,
        )
        usage.add(result)
        checks = verify_quotes(result.output, chosen)
        for statement, check in zip(result.output.statements, checks, strict=True):
            row = statement.model_dump()
            found.append({**row, "value": row["value"] or None, "verified": check.verified})
    usage.failures += [
        f"quote not found on its lines: {s['lines']}" for s in found if not s["verified"]
    ]
    return found


# --- advising on tested candidates ---------------------------------------------------------------


def candidate_text(candidate: dict[str, Any], today: dict[str, Any]) -> str:
    changes = "; ".join(
        f"{c['name']} made {c['direction']}, from {c['from']} to {c['to']} ({c['parameter_id']}"
        f"{', regional policy' if c['regional'] else ''})"
        for c in candidate["changes"]
    )
    broken = [g["title"] for g in candidate["guards"] if g["state"] not in PASSING]
    later = candidate.get("later")
    # With two periods, say which one each result is from, or the model mixes them up.
    searched = " on the earlier period" if later else ""
    parts = [
        candidate["id"],
        f"passes every guard{searched}: {'yes' if candidate['passes'] else 'no'}",
        f"changes: {changes}",
        f"newly within limits: {candidate['newly_within']}",
        f"no longer within limits: {candidate['no_longer_within']}",
        f"within limits: {shown(candidate['within_rate'], 'ratio')} "
        f"(today {shown(today['within_rate'], 'ratio')})",
        f"estimated bad rate: {shown(candidate['estimated_bad_rate'], 'ratio')} "
        f"(today {shown(today['estimated_bad_rate'], 'ratio')})",
    ]
    if broken:
        parts.append(f"guards not passed: {', '.join(broken)}")
    if later:
        # The later period's rates arrive already printed (engine.period_view).
        parts.append(
            f"passes every guard on the later period: {'yes' if later['passes'] else 'no'}"
            f", with {later['within_rate']} within limits and an estimated bad "
            f"rate of {later['estimated_bad_rate']}"
        )
    if candidate["not_accepted_before"]:
        parts.append("a reviewer did not accept these values before")
    return " | ".join(parts)


async def advise(
    findings: Sequence[dict[str, Any]],
    search: dict[str, Any],
    notes: Sequence[dict[str, Any]],
    gateway: Gateway,
    usage: Usage,
) -> dict[str, Any]:
    finding_text = "\n".join(f"{f['id']}: {clean_text(f['text'])}" for f in findings)
    candidate_lines = "\n".join(candidate_text(c, search["today"]) for c in search["candidates"])
    note_text = "\n".join(f"{n['code']} ({n['state']}): {clean_text(n['note'])}" for n in notes)
    result = await gateway.run(
        *ADVISOR,
        {
            "findings": finding_text or "none",
            "candidates": candidate_lines or "none",
            "reviewer_notes": note_text or "none",
        },
        Advice,
    )
    usage.add(result)
    ids = [{"id": f["id"]} for f in findings] + [{"id": c["id"]} for c in search["candidates"]]
    evidence = "\n".join([finding_text, candidate_lines, note_text, json.dumps(ids)])
    passing = {c["id"] for c in search["candidates"] if c["passes"]}
    known_findings = {f["id"] for f in findings}
    suggestions = []
    for item in result.output.suggestions[:3]:
        if item.candidate_id not in passing:
            usage.failures.append(f"a candidate that was not offered: {item.candidate_id}")
            continue
        suggestions.append(
            {
                "candidate_id": item.candidate_id,
                "why": usage.checked(item.why, evidence),
                "check_first": [
                    text for c in item.check_first if (text := usage.checked(c, evidence))
                ],
                "finding_ids": [f for f in item.finding_ids if f in known_findings],
            }
        )
    return {"suggestions": suggestions, "note": usage.checked(result.output.note, evidence)}


# --- the report narrative ------------------------------------------------------------------------


def report_facts(content: dict[str, Any]) -> str:
    lines = ["Changes:"]
    lines += [
        f"- {c['name']} from {c['from']} to {c['to']} ({c['parameter_id']})"
        for c in content["changes"]
    ]
    lines.append("Figures (ID, label, today, proposed):")
    lines += [
        f"- {m['id']}: {m['label']}: today {m['today']}, proposed {m['proposed']}"
        for m in content["metrics"]
    ]
    lines.append("Guards:")
    for guard in content["guards"]:
        value = ""
        if guard["value"] is not None:
            value = f" (proposed {shown(guard['value'], 'ratio')}"
            if guard["today"] is not None:
                value += f", today {shown(guard['today'], 'ratio')}"
            value += ")"
        lines.append(f"- {guard['title']}: {guard['words']}{value}")
    lines.append("Limitations:")
    lines += [f"- {text}" for text in content["limitations"]]
    return "\n".join(clean_text(line) for line in lines)


async def write_narrative(
    content: dict[str, Any], gateway: Gateway, usage: Usage
) -> dict[str, Any]:
    """Writer, then critic, then one rewrite if the critic found something, then code checks."""
    facts = report_facts(content)
    draft = await gateway.run(*WRITER, {"facts": facts, "fixes": "none"}, Narrative)
    usage.add(draft)
    review = await gateway.run(
        *CRITIC,
        {"facts": facts, "draft": clean_text(draft.output.model_dump_json())},
        NarrativeReview,
    )
    usage.add(review)
    if review.output.problems:
        fixes = "\n".join(f"- {clean_text(p)}" for p in review.output.problems)
        draft = await gateway.run(*WRITER, {"facts": facts, "fixes": fixes}, Narrative)
        usage.add(draft)
    metric_ids = {m["id"] for m in content["metrics"]}
    evidence = facts + "\n" + json.dumps([{"id": m} for m in sorted(metric_ids)])

    def points(items: Sequence[Any]) -> list[dict[str, Any]]:
        kept = []
        for point in items[:4]:
            cited = [m for m in point.metric_ids if m in metric_ids]
            if not cited:
                usage.failures.append("a point that cites no figure")
            elif text := usage.checked(point.text, evidence):
                kept.append({"text": text, "metric_ids": cited})
        return kept

    return {
        "status": "ready",
        "summary": usage.checked(draft.output.summary, evidence),
        "benefits": points(draft.output.benefits),
        "risks": points(draft.output.risks),
        "removed": len(usage.failures),
    }
