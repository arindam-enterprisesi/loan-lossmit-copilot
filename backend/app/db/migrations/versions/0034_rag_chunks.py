"""guideline search: the passages' vectors

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-02

``rag_chunks`` holds the searchable form of each guideline passage for search by meaning: the text
that was embedded, its hash, the model and the vector (1024 values, amazon.titan-embed-text-v2:0).
The source files stay the source of truth, so the table can be emptied and rebuilt. It is reference
data: no case, no tenant, no Row-Level Security. A few dozen rows need no vector index. The
``vector`` extension has existed since migration 0001.

Downgrade drops the table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamp(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "rag_chunks",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("passage_id", sa.Text(), nullable=False),
        sa.Column("part_no", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(1024), nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rag_chunks")),
        sa.UniqueConstraint("passage_id", "part_no", name=op.f("uq_rag_chunks_passage_id")),
        sa.CheckConstraint("part_no >= 0", name=op.f("ck_rag_chunks_part_no_non_negative")),
    )


def downgrade() -> None:
    op.drop_table("rag_chunks")
