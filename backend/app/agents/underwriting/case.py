"""What underwriting's agents work from, built in code from the dossier and the findings.

The snapshot and the findings come from stored results; the agents write the narrative only. The
Writer's spec and the report's sections are made here, from the Researcher's checked report.
"""

from __future__ import annotations

from typing import Any

from app.agents.common.classic import Question
from app.agents.common.context import finding_slice, fit
from app.agents.common.dossier import Dossier
from app.agents.common.draft import DraftSpec, render_guidance
from app.agents.common.findings import CodedFinding, build_findings, render_findings
from app.agents.common.logged import NOT_AVAILABLE
from app.agents.config import AgentsConfig
from app.db.enums import ReviewPriority
from app.prompts.schemas.reports import UnderwritingDraft

# What the snapshot shows, from stored results (ref -> label). Missing ones are left out.
SNAPSHOT = (
    ("income.candidate_monthly_income", "candidate_monthly_income"),
    ("assets.documented_assets", "documented_assets"),
    ("assets.funds_to_close", "funds_to_close"),
    ("assets.funds_shortfall", "funds_shortfall"),
    ("assets.monthly_obligations", "monthly_obligations"),
    ("assets.front_end_ratio", "front_end_ratio"),
    ("assets.dti", "dti"),
    ("assets.dti_with_overtime", "dti_with_overtime"),
    ("assets.ltv", "ltv"),
    ("credit.representative_score", "representative_score"),
)
NOTE = (
    "Draft written by the agents from stored results. Every figure comes from a stored "
    "calculation; nothing here is a decision."
)


def snapshot(dossier: Dossier) -> dict[str, str]:
    out = {"borrower": dossier.borrower, "case": dossier.case_ref}
    for ref, label in SNAPSHOT:
        fact = dossier.fact(ref)
        if fact is not None:
            out[label] = fact.value
    return out


def questions(findings: list[CodedFinding], config: AgentsConfig) -> list[Question]:
    """One question per topic (``research_questions``), for the findings it covers."""
    by_question: dict[str, list[str]] = {}
    for f in findings:
        question = config.research_question(f.topic)
        if question and f.draft.priority != ReviewPriority.INFORMATION:
            by_question.setdefault(question, []).append(f.id)
    return [Question(",".join(ids), q, "guidelines") for q, ids in by_question.items()]


def findings_of(dossier: Dossier, config: AgentsConfig) -> list[CodedFinding]:
    """The coded findings of the case (the same list every time: it is code on stored results)."""
    return build_findings(dossier, config)


def findings_text(findings: list[CodedFinding], config: AgentsConfig) -> str:
    """The findings as the Supervisor reads them, inside the block budget."""
    return fit(render_findings(findings), config.context.max_block_chars)


def slices(
    dossier: Dossier, findings: list[CodedFinding], ids: list[str], config: AgentsConfig
) -> str:
    """What a sub-agent is shown of its findings: each one's slice, inside the block budget."""
    wanted = set(ids)
    text = "\n\n".join(finding_slice(dossier, f) for f in findings if f.id in wanted)
    return fit(text, config.context.max_block_chars)


def spec_for(
    dossier: Dossier, findings: list[CodedFinding], research_output: dict[str, Any] | None
) -> DraftSpec:
    guidance = render_guidance(research_output)
    case = f"{dossier.case_ref}: {dossier.borrower}"
    rendered_findings = render_findings(findings)
    dossier_text = dossier.render()

    def variables(fixes: str) -> dict[str, Any]:
        return {
            "case": case,
            "dossier": dossier_text,
            "findings": rendered_findings,
            "guidance": guidance,
            "fixes": fixes,
        }

    return DraftSpec(
        task="underwriting_writer",
        prompt_id="uw-writer@1",
        output_model=UnderwritingDraft,
        variables=variables,
        evidence=f"{dossier_text}\n\nFindings:\n{rendered_findings}\n\nGuidance:\n{guidance}",
        allowed=dossier.allowed_numbers(rendered_findings, guidance),
        known_refs=dossier.refs() | {f.id for f in findings},
        known_findings={f.id for f in findings},
    )


def sections(
    dossier: Dossier,
    findings: list[CodedFinding],
    draft: dict[str, Any] | None,
    research_output: dict[str, Any] | None,
) -> dict[str, Any]:
    refs = research_output.get("references", []) if research_output else None
    out: dict[str, Any] = {
        "snapshot": snapshot(dossier),
        "guideline_references": (
            [{"passage_id": r["passage_id"], "summary": r["summary"]} for r in refs]
            if refs is not None
            else NOT_AVAILABLE
        ),
        "automated_findings_comparison": None,
        "note": NOTE,
    }
    if research_output is not None and "what_if" in research_output:
        # Scenarios the what-if analyst tried: each with its figures and their working, and none
        # of them a stored result.
        out["what_if_scenarios"] = research_output["what_if"]
    if draft is None:
        out.update(
            conflicts=[], missing_information=[NOT_AVAILABLE], potential_risks=[NOT_AVAILABLE]
        )
        return out
    out["conflicts"] = [
        {
            "title": c["title"],
            "detail": c["detail"],
            "evidence": [_evidence(dossier, findings, r) for r in c["evidence_refs"]],
        }
        for c in draft.get("conflicts", [])
    ]
    out["missing_information"] = draft.get("missing_information", [])
    out["potential_risks"] = draft.get("potential_risks", [])
    return out


def _evidence(dossier: Dossier, findings: list[CodedFinding], ref: str) -> dict[str, Any]:
    finding = next((f for f in findings if f.id == ref), None)
    if finding is not None:
        return dict(finding.draft.evidence[0])
    fact = dossier.fact(ref)
    if fact is not None and fact.evidence:
        return {k: v for k, v in fact.evidence.items() if k != "id"}
    return {"type": "rule", "id": ref}
