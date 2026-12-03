"""The dates a person records on a loss mitigation case (docs/database-schema.md; migration 0037).

A kind of date is one chain per case: a first row, then corrections that each name the row they
replace and say why. The row nothing replaces is the current one, and no row is changed or removed
(CLAUDE.md rule 6). Code never works out a date here.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import CaseEventKind
from app.db.models._common import created_at_column, enum_type, tenant_id_column, uuid_pk


class CaseEvent(Base):
    __tablename__ = "case_events"
    __table_args__ = (
        sa.UniqueConstraint("supersedes_id", name="uq_case_events_supersedes_id"),
        sa.Index(
            "uq_case_events_one_first_row",
            "case_id",
            "kind",
            unique=True,
            postgresql_where=sa.text("supersedes_id IS NULL"),
        ),
        sa.CheckConstraint(
            "supersedes_id IS NULL OR (reason IS NOT NULL AND btrim(reason) <> '')",
            name="correction_has_reason",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[CaseEventKind] = mapped_column(enum_type(CaseEventKind, "kind"))
    event_date: Mapped[date] = mapped_column(sa.Date)
    # The row this one corrects.
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("case_events.id", ondelete="CASCADE"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    recorded_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"), index=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()
