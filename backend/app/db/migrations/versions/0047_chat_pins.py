"""chat conversations can be pinned by their owner

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Null means not pinned; the time orders the pinned ones, latest first.
    op.add_column(
        "chat_conversations", sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("chat_conversations", "pinned_at")
