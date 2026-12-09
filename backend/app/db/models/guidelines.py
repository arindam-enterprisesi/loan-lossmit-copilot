"""Guideline search (migration 0034): the searchable form of each loaded passage.

The source files stay the source of truth; this table can be emptied and rebuilt at any time. It is
reference data: no case, no tenant and no Row-Level Security.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models._common import TIMESTAMPTZ, created_at_column, uuid_pk

# The vector size of the embedding model in use (amazon.titan-embed-text-v2:0). Another size needs
# a migration; another model of this size only re-embeds the rows.
EMBEDDING_DIMENSIONS = 1024


class RagChunk(Base):
    """One embedded part of a passage: part 0 is the whole passage."""

    __tablename__ = "rag_chunks"
    __table_args__ = (
        sa.UniqueConstraint("passage_id", "part_no"),
        sa.CheckConstraint("part_no >= 0", name="part_no_non_negative"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    passage_id: Mapped[str] = mapped_column(sa.Text)  # <source id>.<section id>
    part_no: Mapped[int] = mapped_column(sa.Integer, default=0, server_default=sa.text("0"))
    source_id: Mapped[str] = mapped_column(sa.Text)
    section: Mapped[str] = mapped_column(sa.Text)
    heading: Mapped[str] = mapped_column(sa.Text)
    text: Mapped[str] = mapped_column(sa.Text)  # the text that was embedded
    content_hash: Mapped[str] = mapped_column(sa.String(64))  # SHA-256 of ``text``
    embedding_model: Mapped[str] = mapped_column(sa.Text)  # <provider>:<model>
    embedding: Mapped[Any] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMPTZ, server_default=sa.func.now(), nullable=False
    )
