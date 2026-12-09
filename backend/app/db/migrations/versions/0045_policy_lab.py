"""policy lab: past applications, backtests, proposed changes, policy documents, AI runs

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-08
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RULE = "current_tenant() IS NULL OR tenant_id IS NULL OR tenant_id = current_tenant()"
WORK = ("queued", "running", "done", "failed")


def _choice(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def _column(name: str, kind: Any, nullable: bool = False, **more: Any) -> sa.Column[Any]:
    return sa.Column(name, kind, nullable=nullable, **more)


def _table(
    table: str,
    columns: list[sa.Column[Any]],
    refs: tuple[tuple[str, str, str | None], ...] = (),
    indexes: tuple[str, ...] = (),
) -> None:
    keys = [
        sa.ForeignKeyConstraint(
            [column],
            [f"{target}.id"],
            name=op.f(f"fk_{table}_{column}_{target}"),
            ondelete=ondelete,
        )
        for column, target, ondelete in (*refs, ("tenant_id", "tenants", "RESTRICT"))
    ]
    op.create_table(
        table,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        *columns,
        sa.Column("tenant_id", sa.Uuid(), server_default=sa.text("current_tenant()")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        *keys,
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    )
    for column in (*indexes, "tenant_id"):
        op.create_index(op.f(f"ix_{table}_{column}"), table, [column])
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({RULE}) WITH CHECK ({RULE})")


def upgrade() -> None:
    op.execute("CREATE SEQUENCE policy_proposal_seq")
    _table(
        "policy_versions",
        [
            _column("content_hash", sa.String(64)),
            _column("version", sa.String(64)),
            _column("parameters", JSONB),
        ],
        indexes=("content_hash",),
    )
    _table(
        "policy_datasets",
        [
            _column("name", sa.String(200)),
            _column("source", _choice("source", "synthetic", "imported")),
            _column("status", _choice("status", "ready", "blocked")),
            _column("quality", JSONB),
            _column("row_count", sa.Integer()),
            _column("excluded_count", sa.Integer()),
            _column("created_by", sa.Uuid()),
        ],
        refs=(("created_by", "users", None),),
    )
    _table(
        "policy_dataset_rows",
        [
            _column("dataset_id", sa.Uuid()),
            _column("reference", sa.String(64)),
            _column("application_date", sa.Date(), True),
            _column("data", JSONB),
            _column("issues", JSONB),
            _column("excluded", sa.Boolean()),
        ],
        refs=(("dataset_id", "policy_datasets", "CASCADE"),),
        indexes=("dataset_id",),
    )
    _table(
        "policy_backtests",
        [
            _column("dataset_id", sa.Uuid()),
            _column("champion_hash", sa.String(64)),
            _column("scenarios", JSONB),
            _column("summary", JSONB),
            _column("groups", JSONB),
            _column("created_by", sa.Uuid()),
        ],
        refs=(("dataset_id", "policy_datasets", "CASCADE"), ("created_by", "users", None)),
        indexes=("dataset_id",),
    )
    _table(
        "policy_proposals",
        [
            _column(
                "number", sa.Integer(), server_default=sa.text("nextval('policy_proposal_seq')")
            ),
            _column("title", sa.String(200)),
            _column(
                "state",
                _choice("state", "draft", "submitted", "accepted", "not_accepted", "returned"),
            ),
            _column("origin", _choice("origin", "manual", "advisor", "document", "copilot")),
            _column("changes", JSONB),
            _column("base_hash", sa.String(64)),
            _column("rationale", sa.Text()),
            _column("revises_id", sa.Uuid(), True),
            _column("backtest_id", sa.Uuid(), True),
            _column("reports", JSONB),
            _column("created_by", sa.Uuid()),
            _column("submitted_by", sa.Uuid(), True),
            _column("submitted_at", sa.DateTime(timezone=True), True),
            _column("reviewed_by", sa.Uuid(), True),
            _column("reviewed_at", sa.DateTime(timezone=True), True),
            _column("review_note", sa.Text(), True),
        ],
        refs=(
            ("revises_id", "policy_proposals", None),
            ("backtest_id", "policy_backtests", "SET NULL"),
            ("created_by", "users", None),
            ("submitted_by", "users", None),
            ("reviewed_by", "users", None),
        ),
        indexes=("revises_id", "backtest_id"),
    )
    _table(
        "policy_documents",
        [
            _column("file_name", sa.String(200)),
            _column("sha256", sa.String(64)),
            _column("status", _choice("status", *WORK)),
            _column("lines", JSONB),
            _column("rules", JSONB),
            _column("error", sa.Text(), True),
            _column("uploaded_by", sa.Uuid()),
        ],
        refs=(("uploaded_by", "users", None),),
    )
    _table(
        "policy_ai_runs",
        [
            _column("use", _choice("use", "advisor", "report", "extraction")),
            _column("status", _choice("status", *WORK)),
            _column("subject_id", sa.Uuid()),
            _column("model", sa.String(120), True),
            _column("prompt_id", sa.String(64), True),
            _column("input_tokens", sa.Integer(), server_default="0"),
            _column("output_tokens", sa.Integer(), server_default="0"),
            _column("output", JSONB),
            _column("failures", JSONB),
            _column("error", sa.Text(), True),
            _column("created_by", sa.Uuid()),
        ],
        refs=(("created_by", "users", None),),
        indexes=("subject_id",),
    )


def downgrade() -> None:
    for table in (
        "policy_ai_runs",
        "policy_documents",
        "policy_proposals",
        "policy_backtests",
        "policy_dataset_rows",
        "policy_datasets",
        "policy_versions",
    ):
        op.drop_table(table)
    op.execute("DROP SEQUENCE policy_proposal_seq")
