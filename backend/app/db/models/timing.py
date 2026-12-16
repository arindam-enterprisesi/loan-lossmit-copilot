"""The compliance clock's tables (docs/database-schema.md; migration 0038).

``timing_items`` is what code worked out from a configured timing rule: the newest row of a rule is
the current one. ``timing_actions`` is what a person did about one item, with a reason. Rows are
only added (CLAUDE.md rule 6). Nothing here says whether anyone complied (rule 3).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import DraftType, TimingActionKind, TimingStep
from app.db.models._common import (
    TIMESTAMPTZ,
    created_at_column,
    enum_type,
    tenant_id_column,
    uuid_pk,
)


class TimingItem(Base):
    __tablename__ = "timing_items"
    __table_args__ = (
        sa.CheckConstraint(
            "(due_date IS NULL) = (not_computed_reason IS NOT NULL)", name="date_or_reason"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    rule_id: Mapped[str] = mapped_column(sa.String(64))
    rules_version: Mapped[str] = mapped_column(sa.String(32))
    passage_id: Mapped[str] = mapped_column(sa.String(100))
    # The recorded date the rule counts from; null when none is recorded.
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("case_events.id", ondelete="CASCADE"), nullable=True, index=True
    )
    due_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    not_computed_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    working: Mapped[str] = mapped_column(sa.Text)
    input_fingerprint: Mapped[str] = mapped_column(sa.String(64))
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class TimingAction(Base):
    __tablename__ = "timing_actions"
    __table_args__ = (
        sa.CheckConstraint("btrim(reason) <> ''", name="has_reason"),
        sa.CheckConstraint(
            "(kind = 'hold_override') = (step IS NOT NULL)", name="step_of_an_override"
        ),
        sa.CheckConstraint(
            "COALESCE(step = 'release', false) = (draft_type IS NOT NULL)",
            name="draft_of_a_release",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True
    )
    rule_id: Mapped[str] = mapped_column(sa.String(64))
    timing_item_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("timing_items.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[TimingActionKind] = mapped_column(enum_type(TimingActionKind, "kind"))
    step: Mapped[TimingStep | None] = mapped_column(enum_type(TimingStep, "step"), nullable=True)
    draft_type: Mapped[DraftType | None] = mapped_column(
        enum_type(DraftType, "draft_type"), nullable=True
    )
    reason: Mapped[str] = mapped_column(sa.Text)
    by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"), index=True)
    at: Mapped[datetime] = mapped_column(TIMESTAMPTZ, server_default=sa.func.now())
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()
