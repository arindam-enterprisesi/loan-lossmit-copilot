"""case communications: drafts, their versions and what a person recorded about them

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-03

The case communications (specs/002-lm-agent-pipeline).

* ``drafts`` holds a case's one draft of each type and the ``lm_communication`` run its drafter's
  agent runs hang from.
* ``draft_versions`` holds every generation, edit and regeneration with the template and settings
  versions used, the facts the text may repeat and what the checks found. Rows are only added.
* ``draft_actions`` records that a person reviewed a version or recorded its release. Neither is a
  decision, and the system sends nothing.

The tables take their case's tenant from a trigger (migration 0030) and have the
``tenant_isolation`` policy of migration 0032.

Downgrade removes the three tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TYPES = ("case_summary", "missing_document_request", "borrower_status_update")
ORIGINS = ("generated", "edited", "regenerated")
ACTIONS = ("reviewed", "released")
TABLES = ("drafts", "draft_versions", "draft_actions")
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


def _jsonb(name: str, default: str | None = None) -> sa.schema.SchemaItem:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text(default) if default else None,
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "drafts",
        sa.Column("type", _enum("type", TYPES), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        *_case_columns("drafts"),
        _key("drafts", "run_id", "analysis_runs"),
        _person("drafts", "created_by"),
        sa.UniqueConstraint("case_id", "type", name="uq_drafts_case_id_type"),
    )
    for column in ("tenant_id", "run_id"):
        op.create_index(f"ix_drafts_{column}", "drafts", [column])

    op.create_table(
        "draft_versions",
        sa.Column("draft_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("origin", _enum("origin", ORIGINS), nullable=False),
        sa.Column("template_id", sa.String(length=100), nullable=False),
        sa.Column("template_version", sa.String(length=32), nullable=False),
        sa.Column("settings_version", sa.String(length=32), nullable=False),
        _jsonb("sections"),
        _jsonb("facts"),
        sa.Column("input_fingerprint", sa.CHAR(length=64), nullable=False),
        _jsonb("check_results", "'[]'::jsonb"),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        *_case_columns("draft_versions"),
        _key("draft_versions", "draft_id", "drafts"),
        _person("draft_versions", "created_by"),
        sa.UniqueConstraint("draft_id", "version", name="uq_draft_versions_draft_id_version"),
        sa.CheckConstraint("version >= 1", name=op.f("ck_draft_versions_version_positive")),
    )
    for column in ("case_id", "tenant_id"):
        op.create_index(f"ix_draft_versions_{column}", "draft_versions", [column])

    op.create_table(
        "draft_actions",
        sa.Column("draft_version_id", sa.Uuid(), nullable=False),
        sa.Column("kind", _enum("kind", ACTIONS), nullable=False),
        sa.Column("by", sa.Uuid(), nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        *_case_columns("draft_actions"),
        _key("draft_actions", "draft_version_id", "draft_versions"),
        _person("draft_actions", "by"),
    )
    for column in ("case_id", "tenant_id", "draft_version_id"):
        op.create_index(f"ix_draft_actions_{column}", "draft_actions", [column])

    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_set_tenant BEFORE INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION set_tenant_from_case()"
        )
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({RULE}) WITH CHECK ({RULE})")


def downgrade() -> None:
    op.drop_table("draft_actions")
    op.drop_table("draft_versions")
    op.drop_table("drafts")
