"""loss mitigation pipeline: stage records, report annotations and the new names

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-03

The loss mitigation pipeline (specs/002-lm-agent-pipeline) runs a case through stages.

* ``case_stage_records`` says what a stage did, for which inputs (a hash of IDs and versions) and
  what came out of it. Rows are only added; the highest ``seq`` of a stage is its current one.
  Whether a stage is out of date is computed from the hash, never stored.
* ``report_annotations`` holds a person's notes beside report sections.
* ``analysis_runs.feature`` also accepts ``lm_pipeline`` and ``lm_communication``;
  ``agent_runs.agent`` and ``agent_tool_calls.agent`` also accept ``regulation_researcher`` and
  ``communications_drafter``; ``agent_runs`` gains ``skills`` (``name@version`` of each skill an
  agent loaded); both ``config_versions`` kind checks also accept ``pipeline_settings``.

Both new tables take their case's tenant from a trigger (migration 0030) and have the
``tenant_isolation`` policy of migration 0032.

Downgrade removes the new tables and the column, and deletes the rows that carry a new value (they
cannot exist under the old CHECKs).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_FEATURES = (
    "income",
    "assets",
    "credit",
    "hardship",
    "underwriting",
    "lm_recommendation",
    "completeness",
)
NEW_FEATURES = (*OLD_FEATURES, "lm_pipeline", "lm_communication")
OLD_AGENTS = (
    "researcher",
    "writer",
    "critic",
    "supervisor",
    "guideline_researcher",
    "whatif_analyst",
)
NEW_AGENTS = (*OLD_AGENTS, "regulation_researcher", "communications_drafter")
OLD_KINDS = ("checklist", "income_method", "thresholds", "rule_set", "llm", "templates")
NEW_KINDS = (*OLD_KINDS, "pipeline_settings")

STAGES = (
    "intake",
    "documents",
    "hardship_reading",
    "budget",
    "confirmation",
    "rules",
    "research",
    "report",
)
OUTCOMES = ("done", "waiting", "blocked", "failed")
SECTIONS = (
    "waterfall",
    "lender_view",
    "borrower_situation",
    "options",
    "missing_information",
    "compliance_points",
    "items_for_human_review",
)
TABLES = ("case_stage_records", "report_annotations")
RULE = "current_tenant() IS NULL OR tenant_id IS NULL OR tenant_id = current_tenant()"


def _values(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _check(table: str, name: str, column: str, values: tuple[str, ...]) -> None:
    constraint = op.f(f"ck_{table}_{name}")
    op.drop_constraint(constraint, table, type_="check")
    op.create_check_constraint(constraint, table, _values(column, values))


def _checks(features: tuple[str, ...], agents: tuple[str, ...], kinds: tuple[str, ...]) -> None:
    _check("analysis_runs", "feature", "feature", features)
    _check("agent_runs", "agent", "agent", agents)
    _check("agent_tool_calls", "agent", "agent", agents)
    _check("config_versions", "kind", "kind", kinds)
    _check("analysis_run_config_versions", "kind", "kind", kinds)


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


def _run_key(table: str, column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column],
        ["analysis_runs.id"],
        name=op.f(f"fk_{table}_{column}_analysis_runs"),
        ondelete="CASCADE",
    )


def upgrade() -> None:
    _checks(NEW_FEATURES, NEW_AGENTS, NEW_KINDS)
    op.add_column(
        "agent_runs", sa.Column("skills", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )

    op.create_table(
        "case_stage_records",
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("pipeline_run_id", sa.Uuid(), nullable=True),
        sa.Column("stage", _enum("stage", STAGES), nullable=False),
        sa.Column("outcome", _enum("outcome", OUTCOMES), nullable=False),
        sa.Column("input_fingerprint", sa.CHAR(length=64), nullable=False),
        sa.Column("output_run_id", sa.Uuid(), nullable=True),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        *_case_columns("case_stage_records"),
        _run_key("case_stage_records", "pipeline_run_id"),
        _run_key("case_stage_records", "output_run_id"),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_case_stage_records_created_by_users")
        ),
    )
    op.create_index(
        "ix_case_stage_records_case_stage", "case_stage_records", ["case_id", "stage", "seq"]
    )
    for column in ("tenant_id", "pipeline_run_id", "output_run_id"):
        op.create_index(f"ix_case_stage_records_{column}", "case_stage_records", [column])

    op.create_table(
        "report_annotations",
        sa.Column("report_id", sa.Uuid(), nullable=False),
        sa.Column("section", _enum("section", SECTIONS), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        *_case_columns("report_annotations"),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["reports.id"],
            name=op.f("fk_report_annotations_report_id_reports"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_report_annotations_created_by_users")
        ),
    )
    for column in ("case_id", "tenant_id", "report_id"):
        op.create_index(f"ix_report_annotations_{column}", "report_annotations", [column])

    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_set_tenant BEFORE INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION set_tenant_from_case()"
        )
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({RULE}) WITH CHECK ({RULE})")


def downgrade() -> None:
    op.drop_table("report_annotations")
    op.drop_table("case_stage_records")
    op.drop_column("agent_runs", "skills")

    # Rows with a new value cannot exist under the old CHECKs.
    new_agents = _values("agent", NEW_AGENTS[len(OLD_AGENTS) :])
    op.execute(f"DELETE FROM agent_runs WHERE {new_agents}")
    op.execute(f"DELETE FROM agent_tool_calls WHERE {new_agents}")
    new_features = _values("feature", NEW_FEATURES[len(OLD_FEATURES) :])
    op.execute(f"DELETE FROM analysis_runs WHERE {new_features}")
    op.execute("DELETE FROM analysis_run_config_versions WHERE kind = 'pipeline_settings'")
    op.execute("DELETE FROM config_versions WHERE kind = 'pipeline_settings'")
    _checks(OLD_FEATURES, OLD_AGENTS, OLD_KINDS)
