"""rename the role lm_specialist to loss_mitigation

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-06

The two case-working roles are ``underwriter`` and ``loss_mitigation`` (plus the read-only
``admin``). ``users.role`` and ``sign_offs.role`` are VARCHAR with a CHECK constraint, so the
rename drops both constraints, rewrites the rows and recreates the constraints.

``audit_events.role`` is plain text and the audit log is append-only (a trigger blocks UPDATE), so
earlier rows keep the text ``lm_specialist``. Readers of the audit log must accept both values.

Tokens issued before this migration carry ``lm_specialist`` and are refused (401); people sign in
again.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD, NEW = "lm_specialist", "loss_mitigation"

# (table, constraint name as the naming convention builds it, constraint name suffix)
CONSTRAINTS = (("users", "ck_users_role"), ("sign_offs", "ck_sign_offs_role_is_a_role"))


def _swap(old: str, new: str) -> None:
    for table, name in CONSTRAINTS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    for table, _ in CONSTRAINTS:
        op.execute(f"UPDATE {table} SET role = '{new}' WHERE role = '{old}'")
    for table, name in CONSTRAINTS:
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} "
            f"CHECK (role IN ('underwriter', '{new}', 'admin'))"
        )


def upgrade() -> None:
    _swap(OLD, NEW)


def downgrade() -> None:
    _swap(NEW, OLD)
