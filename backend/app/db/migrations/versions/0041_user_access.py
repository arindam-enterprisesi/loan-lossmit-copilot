"""the borrower role, and switching an account off

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-07

``users.role`` gains ``borrower``. ``sign_offs.role`` does not: a borrower never signs off.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STAFF = "'underwriter', 'loss_mitigation', 'admin'"


def _role_check(values: str) -> None:
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role")
    op.execute(f"ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK (role IN ({values}))")


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    _role_check(f"{STAFF}, 'borrower'")


def downgrade() -> None:
    op.execute("DELETE FROM users WHERE role = 'borrower'")
    _role_check(STAFF)
    op.drop_column("users", "is_active")
