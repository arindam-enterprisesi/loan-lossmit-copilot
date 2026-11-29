"""sap schema: a separate Postgres schema for the replicated SAP FS-CML tables

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-29

Creates the empty ``sap`` schema. The SAP tables themselves (business partner, loan, conditions,
flows, customizing, finance) arrive in the migrations after this one, one group per migration.
Keeping them in their own schema stops SAP names (VDARL, BKPF ...) mixing with the copilot's
tables and lets Alembic and the tests tell the two apart. Only ``app.services.sap_sync`` writes
to this schema (docs/database-schema.md, group 6).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA sap")


def downgrade() -> None:
    op.execute("DROP SCHEMA sap")
