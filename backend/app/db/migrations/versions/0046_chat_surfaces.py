"""chat messages keep the cards shown under an answer

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable: an older message has no stored cards and its cards are rebuilt from its look-ups.
    op.add_column("chat_messages", sa.Column("surfaces", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_messages", "surfaces")
