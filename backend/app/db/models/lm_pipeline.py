"""The loss mitigation pipeline's tables (docs/database-schema.md; migration 0035).

``case_stage_records`` says what a stage of a case did, for which inputs and what came out of it.
``report_annotations`` holds a person's notes beside report sections. Rows are only added (CLAUDE.md
rule 6): a stage run again is a new record, and the highest ``seq`` of a stage is its current one.
Nothing here is a decision (rule 3).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import CaseStageOutcome, PipelineStage, ReportSection
from app.db.models._common import created_at_column, enum_type, tenant_id_column, uuid_pk


class CaseStageRecord(Base):
    __tablename__ = "case_stage_records"
    __table_args__ = (sa.Index("ix_case_stage_records_case_stage", "case_id", "stage", "seq"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    # The order records were written in, also within one transaction.
    seq: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=False))
    case_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("cases.id", ondelete="CASCADE"))
    # The pipeline pass that wrote it; NULL when written outside a pass (a refresh, a re-run).
    pipeline_run_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    stage: Mapped[PipelineStage] = mapped_column(enum_type(PipelineStage, "stage"))
    outcome: Mapped[CaseStageOutcome] = mapped_column(enum_type(CaseStageOutcome, "outcome"))
    # SHA-256 over the IDs and versions of the stage's inputs (research R4).
    input_fingerprint: Mapped[str] = mapped_column(sa.CHAR(64))
    # The stage's auditable output when it is an analysis run. Other outputs (the loan record, the
    # hardship profile, the report) are named in ``detail["output"]``.
    output_run_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # Reason codes and IDs only, never document text.
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=sa.text("'{}'::jsonb")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id"), nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class ReportAnnotation(Base):
    __tablename__ = "report_annotations"

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    report_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("reports.id", ondelete="CASCADE"), index=True
    )
    section: Mapped[ReportSection] = mapped_column(enum_type(ReportSection, "section"))
    text: Mapped[str] = mapped_column(sa.Text)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()
