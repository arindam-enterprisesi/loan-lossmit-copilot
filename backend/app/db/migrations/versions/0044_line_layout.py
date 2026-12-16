"""table rows keep their columns: lines.layout_text

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("lines", sa.Column("layout_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("lines", "layout_text")
