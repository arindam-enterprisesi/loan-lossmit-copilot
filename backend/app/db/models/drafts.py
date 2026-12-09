"""The case communications' tables (docs/database-schema.md; migration 0036).

A case has one draft of each type. Every generation, edit or regeneration adds a version, so nothing
a person or the drafter wrote is lost (CLAUDE.md rule 6). ``draft_actions`` records that a person
reviewed a version or recorded its release; neither is a decision (rule 3), and the system sends
nothing.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import DraftActionKind, DraftOrigin, DraftType
from app.db.models._common import (
    TIMESTAMPTZ,
    created_at_column,
    enum_type,
    tenant_id_column,
    uuid_pk,
)


class Draft(Base):
    __tablename__ = "drafts"
    __table_args__ = (sa.UniqueConstraint("case_id", "type", name="uq_drafts_case_id_type"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("cases.id", ondelete="CASCADE"))
    type: Mapped[DraftType] = mapped_column(enum_type(DraftType, "type"))
    # The ``lm_communication`` run the drafter's agent runs hang from.
    run_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class DraftVersion(Base):
    __tablename__ = "draft_versions"
    __table_args__ = (
        sa.UniqueConstraint("draft_id", "version", name="uq_draft_versions_draft_id_version"),
        sa.CheckConstraint("version >= 1", name="version_positive"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    draft_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("drafts.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(sa.Integer)
    origin: Mapped[DraftOrigin] = mapped_column(enum_type(DraftOrigin, "origin"))
    template_id: Mapped[str] = mapped_column(sa.String(100))
    template_version: Mapped[str] = mapped_column(sa.String(32))
    settings_version: Mapped[str] = mapped_column(sa.String(32))
    # [{id, kind, title, text, sha256, max_chars}]
    sections: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # [{ref, value, working}]: every figure and date a section may contain.
    facts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # Differs from the case's current one once something the draft rests on has changed.
    input_fingerprint: Mapped[str] = mapped_column(sa.CHAR(64))
    # [{section, check, detail, regenerated, flagged}]; a flagged one holds back the release.
    check_results: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=sa.text("'[]'::jsonb")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id"), nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class DraftAction(Base):
    """A person reviewed a version of a draft, or recorded that it was released."""

    __tablename__ = "draft_actions"

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    draft_version_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("draft_versions.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[DraftActionKind] = mapped_column(enum_type(DraftActionKind, "kind"))
    by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    at: Mapped[datetime] = mapped_column(TIMESTAMPTZ, server_default=sa.func.now())
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()
