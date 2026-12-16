"""case events: the dates a person records on a loss mitigation case

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-03

Intake (specs/002-lm-agent-pipeline).

``case_events`` holds a request for assistance and the other dates a person records. A kind of
date is one chain per case: a first row, then corrections that each name the row they replace and
give a reason. Rows are only added.

The table takes its case's tenant from a trigger (migration 0030) and has the ``tenant_isolation``
policy of migration 0032.

Downgrade removes the table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "application_received",
    "application_complete",
    "earliest_unpaid_due_date",
    "foreclosure_sale_date",
    "first_foreclosure_filing",
)
RULE = "current_tenant() IS NULL OR tenant_id IS NULL OR tenant_id = current_tenant()"


def _enum(name: str, values: tuple[str, ...]) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def _case_columns(table: str) -> list[sa.schema.SchemaItem]:
    """id, case_id, tenant_id and created_at with their keys: every new case table starts here."""
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f(f"fk_{table}_case_id_cases"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f(f"fk_{table}_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    ]


def _key(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column],
        [f"{target}.id"],
        name=op.f(f"fk_{table}_{column}_{target}"),
        ondelete="CASCADE",
    )


def _person(table: str, column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["users.id"], name=op.f(f"fk_{table}_{column}_users"))


def upgrade() -> None:
    op.create_table(
        "case_events",
        sa.Column("kind", _enum("kind", KINDS), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=False),
        *_case_columns("case_events"),
        _key("case_events", "supersedes_id", "case_events"),
        _person("case_events", "recorded_by"),
        sa.UniqueConstraint("supersedes_id", name="uq_case_events_supersedes_id"),
        sa.CheckConstraint(
            "supersedes_id IS NULL OR (reason IS NOT NULL AND btrim(reason) <> '')",
            name=op.f("ck_case_events_correction_has_reason"),
        ),
    )
    for column in ("case_id", "tenant_id", "recorded_by"):
        op.create_index(f"ix_case_events_{column}", "case_events", [column])
    op.create_index(
        "uq_case_events_one_first_row",
        "case_events",
        ["case_id", "kind"],
        unique=True,
        postgresql_where=sa.text("supersedes_id IS NULL"),
    )
    op.execute(
        "CREATE TRIGGER case_events_set_tenant BEFORE INSERT ON case_events "
        "FOR EACH ROW EXECUTE FUNCTION set_tenant_from_case()"
    )
    op.execute("ALTER TABLE case_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE case_events FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON case_events USING ({RULE}) WITH CHECK ({RULE})")


def downgrade() -> None:
    op.drop_table("case_events")
