"""Provenance columns for source-derived and AI-derived records (docs/database-schema.md).

A value that came from a document, a model or another system should say where it came from and
whether a person has checked it. These columns are all optional, so a table that gains them keeps
working untouched; the services that read from SAP, and the review screens, fill them as they
arrive. A person's check (``verified_by`` and ``verified_at``) is a record that someone looked, not
a decision about the borrower or the loan.

``record_version`` starts at 1 and counts the revisions of the row; nothing overwrites the earlier
value (CLAUDE.md rule 6), it is the audit trail that keeps those.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models._common import TIMESTAMPTZ


class ProvenanceMixin:
    source_system: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    source_table: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    # The source's own key for the record, for example {"bukrs": "1000", "ranl": "MTG..."}.
    source_record_key: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)
    verified_by: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id"), nullable=True)
    # 0 to 1: how sure the reader was. Where a table also has ``certainty`` (high, medium, low),
    # that stays the label people see.
    confidence_score: Mapped[Decimal | None] = mapped_column(sa.Numeric(5, 4), nullable=True)
    record_version: Mapped[int] = mapped_column(sa.Integer, default=1, server_default="1")


def provenance_checks() -> tuple[sa.CheckConstraint, ...]:
    """The CHECKs that go with ``ProvenanceMixin``. Each table needs its own instances."""
    return (
        sa.CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1)",
            name="confidence_score_in_range",
        ),
        sa.CheckConstraint("record_version >= 1", name="record_version_positive"),
        sa.CheckConstraint(
            "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'",
            name="source_record_key_is_object",
        ),
        sa.CheckConstraint(
            "(verified_at IS NULL) = (verified_by IS NULL)", name="verified_has_who_and_when"
        ),
    )
