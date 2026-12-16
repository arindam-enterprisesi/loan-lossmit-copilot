"""Read one case's trail rows from Postgres, for ``trace_builder``.

Each query names the columns it wants. Figures, line text, names, file names and free text are
never selected, so they cannot reach the graph however the builder changes. Evidence columns that
are JSON (calculation, finding and flag evidence, report sections, waterfall conditions) are
passed on whole and read by the builder's allow-lists, which copy ids only.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AgentRun,
    AgentToolCall,
    AnalysisRun,
    AnalysisRunConfigVersion,
    ApplicationOutcome,
    AuditEvent,
    Calculation,
    Case,
    ConfigVersion,
    Document,
    Finding,
    Flag,
    PolicyEvaluation,
    Report,
    SignOff,
    TimingItem,
    WaterfallResult,
)
from app.db.tenant import set_session_tenant
from app.services.graph.trace_builder import EVENT_ACTIONS


class CaseNotFound(LookupError):
    pass


def _rows(result: sa.engine.Result[Any]) -> list[dict[str, Any]]:
    return [dict(row._mapping) for row in result]


async def case_refs(session: AsyncSession) -> list[str]:
    """Every case reference, for ``--all-cases``."""
    return list((await session.execute(sa.select(Case.case_ref).order_by(Case.case_ref))).scalars())


async def read_case(session: AsyncSession, case: str) -> dict[str, Any]:
    """The rows for the case with this reference (``LM-0001``) or id."""
    try:
        match = Case.id == uuid.UUID(case)
    except ValueError:
        match = Case.case_ref == case
    head = (
        await session.execute(
            sa.select(
                Case.id, Case.case_ref.label("ref"), Case.pillar, Case.product, Case.tenant_id
            ).where(match)
        )
    ).first()
    if head is None:
        raise CaseNotFound(case)
    set_session_tenant(session, str(head.tenant_id) if head.tenant_id else None)
    cid = head.id

    async def one(statement: Any) -> list[dict[str, Any]]:
        return _rows(await session.execute(statement))

    runs = await one(
        sa.select(
            AnalysisRun.id,
            AnalysisRun.feature,
            AnalysisRun.status,
            AnalysisRun.finished_at,
            # {kind: {name, version, label, hash}}: some runs (the rule set, the hardship
            # reading) record their settings here and not in the relational table
            AnalysisRun.config_versions,
        )
        .where(AnalysisRun.case_id == cid)
        .order_by(AnalysisRun.created_at)
    )
    run_ids = [r["id"] for r in runs]
    reports = await one(
        sa.select(
            Report.id, Report.run_id, Report.kind, Report.version, Report.status, Report.sections
        )
        .where(Report.case_id == cid)
        .order_by(Report.created_at)
    )
    timing = await one(
        sa.select(
            TimingItem.id, TimingItem.rule_id, TimingItem.rules_version, TimingItem.passage_id
        )
        .where(TimingItem.case_id == cid)
        .order_by(TimingItem.created_at)
    )
    versions = {t["rules_version"] for t in timing}
    return {
        "case": {
            "id": head.id,
            "ref": head.ref,
            "pillar": head.pillar,
            "product": head.product,
        },
        "documents": await one(
            sa.select(Document.id, Document.doc_type).where(Document.case_id == cid)
        ),
        "runs": runs,
        "config_links": await one(
            sa.select(
                AnalysisRunConfigVersion.run_id,
                ConfigVersion.kind,
                ConfigVersion.name,
                ConfigVersion.version,
                ConfigVersion.content_hash.label("hash"),
                ConfigVersion.label,
            )
            .join(ConfigVersion, ConfigVersion.id == AnalysisRunConfigVersion.config_version_id)
            .where(AnalysisRunConfigVersion.run_id.in_(run_ids))
        ),
        # name, unit and the evidence links; never value, formula, inputs or working
        "calculations": await one(
            sa.select(
                Calculation.id,
                Calculation.run_id,
                Calculation.name,
                Calculation.unit,
                Calculation.evidence,
            ).where(Calculation.case_id == cid)
        ),
        # code, severity, status and where it points; never the message or reason
        "flags": await one(
            sa.select(
                Flag.id,
                Flag.run_id,
                Flag.code,
                Flag.severity,
                Flag.status,
                Flag.document_id,
                Flag.evidence,
            ).where(Flag.case_id == cid)
        ),
        "reports": reports,
        # priority and the evidence links; never the title or detail
        "findings": await one(
            sa.select(
                Finding.id, Finding.report_id, Finding.priority, Finding.flag_id, Finding.evidence
            ).where(Finding.report_id.in_([r["id"] for r in reports]))
        ),
        "waterfall": await one(
            sa.select(
                WaterfallResult.run_id,
                WaterfallResult.option,
                WaterfallResult.status,
                WaterfallResult.original_status,
                WaterfallResult.rule_set_version,
                WaterfallResult.overridden,
                WaterfallResult.conditions,
            ).where(WaterfallResult.run_id.in_(run_ids))
        ),
        "timing_items": timing,
        "timing_configs": await one(
            sa.select(
                ConfigVersion.kind,
                ConfigVersion.name,
                ConfigVersion.version,
                ConfigVersion.content_hash.label("hash"),
                ConfigVersion.label,
            ).where(
                ConfigVersion.name == "timing_rules",
                ConfigVersion.version.in_(versions),
            )
        ),
        # prompt id, model and counts; never the output or the error text
        "agent_runs": await one(
            sa.select(
                AgentRun.id,
                AgentRun.run_id,
                AgentRun.agent,
                AgentRun.prompt_id,
                AgentRun.model,
                AgentRun.provider,
                AgentRun.attempt,
            ).where(AgentRun.case_id == cid)
        ),
        # which ids a tool call read; never its arguments or its summary
        "tool_calls": await one(
            sa.select(AgentToolCall.run_id, AgentToolCall.agent, AgentToolCall.evidence_refs)
            .where(AgentToolCall.case_id == cid)
            .order_by(AgentToolCall.seq)
        ),
        # who and when; never the note or the reasons
        "sign_offs": await one(
            sa.select(
                SignOff.id,
                SignOff.report_id,
                SignOff.report_version,
                SignOff.signed_by,
                SignOff.role,
                SignOff.stage,
                SignOff.outcome,
                SignOff.signed_at,
            ).where(SignOff.case_id == cid)
        ),
        "evaluations": await one(
            sa.select(
                PolicyEvaluation.id,
                PolicyEvaluation.mode,
                PolicyEvaluation.pack_version,
                PolicyEvaluation.pack_hash,
            ).where(PolicyEvaluation.case_id == cid)
        ),
        # the outcome a person recorded; never the reasons or the amounts
        "outcomes": await one(
            sa.select(
                ApplicationOutcome.id,
                ApplicationOutcome.report_id,
                ApplicationOutcome.evaluation_id,
                ApplicationOutcome.outcome,
                ApplicationOutcome.recorded_by,
                ApplicationOutcome.created_at,
            ).where(ApplicationOutcome.case_id == cid)
        ),
        # what a person changed, signed or recorded: the action, who, when and what about
        "events": await one(
            sa.select(
                AuditEvent.id,
                AuditEvent.at,
                AuditEvent.actor_id,
                AuditEvent.action,
                AuditEvent.entity_id,
            )
            .where(AuditEvent.case_id == cid, AuditEvent.action.in_(sorted(EVENT_ACTIONS)))
            .order_by(AuditEvent.id)
        ),
    }
