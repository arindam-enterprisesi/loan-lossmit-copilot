"""timing: the compliance clock's computed items and what a person did about them

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-03

Compliance clock (specs/002-lm-agent-pipeline).

``timing_items`` holds each date code worked out from a configured timing rule, with its working;
the newest row of a rule is the current one. ``timing_actions`` records that a person marked an
item dealt with, or overrode a hold, with a reason. An action belongs to one item, so a new date
needs a new action. Rows are only added.

Both tables take their case's tenant from a trigger (migration 0030) and have the
``tenant_isolation`` policy of migration 0032.

Downgrade removes the tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = ("dealt_with", "hold_override")
STEPS = ("release", "sign_off")
DRAFT_TYPES = ("case_summary", "missing_document_request", "borrower_status_update")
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


def _secure(table: str, columns: tuple[str, ...]) -> None:
    for column in columns:
        op.create_index(f"ix_{table}_{column}", table, [column])
    op.execute(
        f"CREATE TRIGGER {table}_set_tenant BEFORE INSERT ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION set_tenant_from_case()"
    )
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({RULE}) WITH CHECK ({RULE})")


def upgrade() -> None:
    op.create_table(
        "timing_items",
        sa.Column("rule_id", sa.String(64), nullable=False),
        sa.Column("rules_version", sa.String(32), nullable=False),
        sa.Column("passage_id", sa.String(100), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("not_computed_reason", sa.Text(), nullable=True),
        sa.Column("working", sa.Text(), nullable=False),
        sa.Column("input_fingerprint", sa.String(64), nullable=False),
        *_case_columns("timing_items"),
        _key("timing_items", "event_id", "case_events"),
        sa.CheckConstraint(
            "(due_date IS NULL) = (not_computed_reason IS NOT NULL)",
            name=op.f("ck_timing_items_date_or_reason"),
        ),
    )
    _secure("timing_items", ("case_id", "tenant_id", "event_id"))

    op.create_table(
        "timing_actions",
        sa.Column("rule_id", sa.String(64), nullable=False),
        sa.Column("timing_item_id", sa.Uuid(), nullable=False),
        sa.Column("kind", _enum("kind", KINDS), nullable=False),
        sa.Column("step", _enum("step", STEPS), nullable=True),
        sa.Column("draft_type", _enum("draft_type", DRAFT_TYPES), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("by", sa.Uuid(), nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        *_case_columns("timing_actions"),
        _key("timing_actions", "timing_item_id", "timing_items"),
        _person("timing_actions", "by"),
        sa.CheckConstraint("btrim(reason) <> ''", name=op.f("ck_timing_actions_has_reason")),
        sa.CheckConstraint(
            "(kind = 'hold_override') = (step IS NOT NULL)",
            name=op.f("ck_timing_actions_step_of_an_override"),
        ),
        sa.CheckConstraint(
            "COALESCE(step = 'release', false) = (draft_type IS NOT NULL)",
            name=op.f("ck_timing_actions_draft_of_a_release"),
        ),
    )
    _secure("timing_actions", ("case_id", "tenant_id", "timing_item_id", "by"))


def downgrade() -> None:
    op.drop_table("timing_actions")
    op.drop_table("timing_items")
