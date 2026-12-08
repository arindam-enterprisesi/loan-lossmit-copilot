"""Policy lab: datasets of past applications, backtests, proposed changes and policy documents.

Nothing here touches a case or a live policy check. Money stays inside JSON as text.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import (
    PolicyAiUse,
    PolicyDatasetSource,
    PolicyDatasetStatus,
    PolicyProposalOrigin,
    PolicyProposalState,
    PolicyWorkStatus,
)
from app.db.models._common import TIMESTAMPTZ, created_at_column, enum_type, uuid_pk


def _tenant() -> Mapped[uuid.UUID | None]:
    """No case to take the tenant from, so it comes from the request's setting."""
    return mapped_column(
        sa.ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
        server_default=sa.text("current_tenant()"),
    )


class PolicyVersion(Base):
    """A champion policy the lab has seen, kept whole so versions compare after files change."""

    __tablename__ = "policy_versions"

    id: Mapped[uuid.UUID] = uuid_pk()
    content_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    version: Mapped[str] = mapped_column(sa.String(64))
    parameters: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    tenant_id: Mapped[uuid.UUID | None] = _tenant()
    created_at: Mapped[datetime] = created_at_column()


class PolicyDataset(Base):
    __tablename__ = "policy_datasets"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(200))
    source: Mapped[PolicyDatasetSource] = mapped_column(enum_type(PolicyDatasetSource, "source"))
    status: Mapped[PolicyDatasetStatus] = mapped_column(enum_type(PolicyDatasetStatus, "status"))
    quality: Mapped[dict[str, Any]] = mapped_column(JSONB)
    row_count: Mapped[int] = mapped_column(sa.Integer)
    excluded_count: Mapped[int] = mapped_column(sa.Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    tenant_id: Mapped[uuid.UUID | None] = _tenant()
    created_at: Mapped[datetime] = created_at_column()


class PolicyDatasetRow(Base):
    __tablename__ = "policy_dataset_rows"

    id: Mapped[uuid.UUID] = uuid_pk()
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("policy_datasets.id", ondelete="CASCADE"), index=True
    )
    reference: Mapped[str] = mapped_column(sa.String(64))
    application_date: Mapped[date | None] = mapped_column(sa.Date)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)  # inputs and what happened
    issues: Mapped[list[str]] = mapped_column(JSONB)
    excluded: Mapped[bool] = mapped_column(sa.Boolean)
    tenant_id: Mapped[uuid.UUID | None] = _tenant()
    created_at: Mapped[datetime] = created_at_column()


class PolicyBacktest(Base):
    __tablename__ = "policy_backtests"

    id: Mapped[uuid.UUID] = uuid_pk()
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("policy_datasets.id", ondelete="CASCADE"), index=True
    )
    champion_hash: Mapped[str] = mapped_column(sa.String(64))
    scenarios: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB)
    groups: Mapped[dict[str, list[str]]] = mapped_column(JSONB)  # row id -> group per policy
    created_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    tenant_id: Mapped[uuid.UUID | None] = _tenant()
    created_at: Mapped[datetime] = created_at_column()


class PolicyProposal(Base):
    """A change a person may send for review. It never changes the policy by itself."""

    __tablename__ = "policy_proposals"

    id: Mapped[uuid.UUID] = uuid_pk()
    number: Mapped[int] = mapped_column(
        sa.Integer, server_default=sa.text("nextval('policy_proposal_seq')")
    )
    title: Mapped[str] = mapped_column(sa.String(200))
    state: Mapped[PolicyProposalState] = mapped_column(enum_type(PolicyProposalState, "state"))
    origin: Mapped[PolicyProposalOrigin] = mapped_column(
        enum_type(PolicyProposalOrigin, "origin")
    )
    changes: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    base_hash: Mapped[str] = mapped_column(sa.String(64))
    rationale: Mapped[str] = mapped_column(sa.Text)
    revises_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("policy_proposals.id"), index=True
    )
    backtest_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("policy_backtests.id", ondelete="SET NULL"), index=True
    )
    reports: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)  # added to, never replaced
    created_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)
    review_note: Mapped[str | None] = mapped_column(sa.Text)
    tenant_id: Mapped[uuid.UUID | None] = _tenant()
    created_at: Mapped[datetime] = created_at_column()


class PolicyDocument(Base):
    __tablename__ = "policy_documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    file_name: Mapped[str] = mapped_column(sa.String(200))
    sha256: Mapped[str] = mapped_column(sa.String(64))
    status: Mapped[PolicyWorkStatus] = mapped_column(enum_type(PolicyWorkStatus, "status"))
    lines: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)  # reviews are appended to each
    error: Mapped[str | None] = mapped_column(sa.Text)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    tenant_id: Mapped[uuid.UUID | None] = _tenant()
    created_at: Mapped[datetime] = created_at_column()


class PolicyAiRun(Base):
    """Each use of a model in the lab, and what its checks removed."""

    __tablename__ = "policy_ai_runs"

    id: Mapped[uuid.UUID] = uuid_pk()
    use: Mapped[PolicyAiUse] = mapped_column(enum_type(PolicyAiUse, "use"))
    status: Mapped[PolicyWorkStatus] = mapped_column(enum_type(PolicyWorkStatus, "status"))
    subject_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, index=True)
    model: Mapped[str | None] = mapped_column(sa.String(120))
    prompt_id: Mapped[str | None] = mapped_column(sa.String(64))
    input_tokens: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    output: Mapped[dict[str, Any]] = mapped_column(JSONB)
    failures: Mapped[list[str]] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(sa.Text)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    tenant_id: Mapped[uuid.UUID | None] = _tenant()
    created_at: Mapped[datetime] = created_at_column()
