"""The agent graph's own tables (migration 0033): the tool-call log and the graph's checkpoints.

All three hang off an ``analysis_runs`` row, carry their case and tenant (a trigger fills both from
the run), go when the run goes, and sit behind the same tenant policy as the other case-scoped
tables. A checkpoint is the graph's short-term memory for one run: its state after a step, so a
stopped run can carry on. Checkpoint bytes are written and read only by ``app.agents.checkpoint``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import AgentRunName
from app.db.models._common import (
    TIMESTAMPTZ,
    created_at_column,
    enum_type,
    tenant_id_column,
    uuid_pk,
)


class AgentToolCall(Base):
    """One call of a tool by an agent: what was asked (IDs and parameters), what came back as a
    short summary and the evidence references it returned. The audit trail of Feature Design 6.6."""

    __tablename__ = "agent_tool_calls"
    __table_args__ = (
        sa.CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration_non_negative"),
        sa.Index("ix_agent_tool_calls_run_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    # Insertion order: rows made in one transaction share a created_at, so this orders the trail.
    seq: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=False))
    run_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    case_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    agent: Mapped[AgentRunName] = mapped_column(enum_type(AgentRunName, "agent"))
    # The finding or option the agent was working on (F1, repayment_plan ...), when there is one.
    scope: Mapped[str | None] = mapped_column(sa.String(100), nullable=True)
    tool: Mapped[str] = mapped_column(sa.String(64))
    # IDs and parameters only, never document text (logs hold IDs: rule in CLAUDE.md).
    arguments: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=sa.text("'{}'::jsonb")
    )
    result_summary: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    evidence_refs: Mapped[list[str]] = mapped_column(
        ARRAY(sa.Text), default=list, server_default=sa.text("'{}'")
    )
    error: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class AgentCheckpoint(Base):
    """The graph's state after one step of one run (the thread is the run)."""

    __tablename__ = "agent_checkpoints"
    __table_args__ = (
        sa.UniqueConstraint(
            "run_id",
            "checkpoint_ns",
            "checkpoint_id",
            name="uq_agent_checkpoints_run_id_checkpoint_ns_checkpoint_id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    case_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    # "" for the main graph, the sub-graph's name for a sub-graph.
    checkpoint_ns: Mapped[str] = mapped_column(sa.String(255), default="", server_default="")
    checkpoint_id: Mapped[str] = mapped_column(sa.String(64))
    parent_checkpoint_id: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    type: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)
    checkpoint: Mapped[bytes] = mapped_column(sa.LargeBinary)
    checkpoint_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=sa.text("'{}'::jsonb")
    )
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class AgentCheckpointWrite(Base):
    """A write a task made in a step, kept until the step's checkpoint is complete."""

    __tablename__ = "agent_checkpoint_writes"
    __table_args__ = (
        sa.UniqueConstraint(
            "run_id",
            "checkpoint_ns",
            "checkpoint_id",
            "task_id",
            "idx",
            name="uq_agent_checkpoint_writes_run_ns_checkpoint_task_idx",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    case_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    checkpoint_ns: Mapped[str] = mapped_column(sa.String(255), default="", server_default="")
    checkpoint_id: Mapped[str] = mapped_column(sa.String(64))
    task_id: Mapped[str] = mapped_column(sa.String(64))
    task_path: Mapped[str] = mapped_column(sa.String(255), default="", server_default="")
    idx: Mapped[int] = mapped_column(sa.Integer)
    channel: Mapped[str] = mapped_column(sa.String(255))
    type: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)
    blob: Mapped[bytes] = mapped_column(sa.LargeBinary)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()
