"""agent graph: sub-agent names, tokens, tool-call log and checkpoints; agent runs under RLS

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-01

The agents move to a graph (a Supervisor, the Researcher's sub-agents, the Writer and the Critic).

* ``agent_runs.agent`` also accepts ``supervisor``, ``guideline_researcher`` and ``whatif_analyst``.
  The three original names are unchanged, and only those can be re-run alone through the API.
* ``agent_runs`` gains ``input_tokens`` and ``output_tokens``.
* ``agent_tool_calls`` is the audit trail of tool use (Feature Design 6.6, Audit Store).
* ``agent_checkpoints`` and ``agent_checkpoint_writes`` hold the graph's state after each step, so
  a stopped run can carry on (short-term memory; the thread is the run). Our own tables, not the
  library's, so they sit behind tenant security and go with their run.

``agent_runs`` was not under Row-Level Security (it reached its case only through the run). It, and
the three new tables, now carry ``case_id`` and ``tenant_id`` and get the ``tenant_isolation``
policy of migration 0032. A trigger fills both from the run when an insert does not give them, so no
writer has to change. Nothing changes for existing rows beyond the backfill.

Downgrade removes the new tables and columns and deletes ``agent_runs`` rows that carry a new agent
name (they cannot exist under the old CHECK).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_AGENTS = ("researcher", "writer", "critic")
NEW_AGENTS = (*OLD_AGENTS, "supervisor", "guideline_researcher", "whatif_analyst")
RLS_TABLES = ("agent_runs", "agent_tool_calls", "agent_checkpoints", "agent_checkpoint_writes")
RULE = "current_tenant() IS NULL OR tenant_id IS NULL OR tenant_id = current_tenant()"

FUNCTION = """
CREATE FUNCTION set_case_and_tenant_from_run() RETURNS trigger AS $$
BEGIN
    IF NEW.case_id IS NULL THEN
        SELECT r.case_id, COALESCE(NEW.tenant_id, r.tenant_id)
          INTO NEW.case_id, NEW.tenant_id
          FROM analysis_runs r WHERE r.id = NEW.run_id;
    ELSIF NEW.tenant_id IS NULL THEN
        SELECT c.tenant_id INTO NEW.tenant_id FROM cases c WHERE c.id = NEW.case_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _scope_columns(table: str) -> list[sa.schema.SchemaItem]:
    """run_id, case_id and tenant_id with their keys: how every agent table reaches its run."""
    return [
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.id"],
            name=op.f(f"fk_{table}_run_id_analysis_runs"),
            ondelete="CASCADE",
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
    ]


def upgrade() -> None:
    # --- agent_runs: more names, token counts, and a case and tenant of its own ---------------
    op.drop_constraint(op.f("ck_agent_runs_agent"), "agent_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_agent_runs_agent"),
        "agent_runs",
        "agent IN (" + ", ".join(f"'{a}'" for a in NEW_AGENTS) + ")",
    )
    op.add_column("agent_runs", sa.Column("input_tokens", sa.Integer(), nullable=True))
    op.add_column("agent_runs", sa.Column("output_tokens", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_agent_runs_tokens_non_negative"),
        "agent_runs",
        "(input_tokens IS NULL OR input_tokens >= 0) "
        "AND (output_tokens IS NULL OR output_tokens >= 0)",
    )
    op.add_column("agent_runs", sa.Column("case_id", sa.Uuid(), nullable=True))
    op.add_column("agent_runs", sa.Column("tenant_id", sa.Uuid(), nullable=True))
    op.execute(
        "UPDATE agent_runs a SET case_id = r.case_id, tenant_id = r.tenant_id "
        "FROM analysis_runs r WHERE r.id = a.run_id"
    )
    op.alter_column("agent_runs", "case_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_agent_runs_case_id_cases"),
        "agent_runs",
        "cases",
        ["case_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        op.f("fk_agent_runs_tenant_id_tenants"),
        "agent_runs",
        "tenants",
        ["tenant_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_agent_runs_case_id", "agent_runs", ["case_id"])
    op.create_index("ix_agent_runs_tenant_id", "agent_runs", ["tenant_id"])

    # --- the tool-call log --------------------------------------------------------------------
    op.create_table(
        "agent_tool_calls",
        _id(),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("agent", _enum("agent", *NEW_AGENTS), nullable=False),
        sa.Column("scope", sa.String(length=100), nullable=True),
        sa.Column("tool", sa.String(length=64), nullable=False),
        sa.Column(
            "arguments",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column(
            "evidence_refs",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        *_scope_columns("agent_tool_calls"),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name=op.f("ck_agent_tool_calls_duration_non_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_tool_calls")),
    )
    op.create_index("ix_agent_tool_calls_run_id", "agent_tool_calls", ["run_id"])
    op.create_index("ix_agent_tool_calls_case_id", "agent_tool_calls", ["case_id"])
    op.create_index("ix_agent_tool_calls_tenant_id", "agent_tool_calls", ["tenant_id"])

    # --- the graph's checkpoints --------------------------------------------------------------
    op.create_table(
        "agent_checkpoints",
        _id(),
        sa.Column("checkpoint_ns", sa.String(length=255), server_default="", nullable=False),
        sa.Column("checkpoint_id", sa.String(length=64), nullable=False),
        sa.Column("parent_checkpoint_id", sa.String(length=64), nullable=True),
        sa.Column("type", sa.String(length=32), nullable=True),
        sa.Column("checkpoint", sa.LargeBinary(), nullable=False),
        sa.Column(
            "checkpoint_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        _created_at(),
        *_scope_columns("agent_checkpoints"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_checkpoints")),
        sa.UniqueConstraint(
            "run_id",
            "checkpoint_ns",
            "checkpoint_id",
            name="uq_agent_checkpoints_run_id_checkpoint_ns_checkpoint_id",
        ),
    )
    op.create_index("ix_agent_checkpoints_case_id", "agent_checkpoints", ["case_id"])
    op.create_index("ix_agent_checkpoints_tenant_id", "agent_checkpoints", ["tenant_id"])

    op.create_table(
        "agent_checkpoint_writes",
        _id(),
        sa.Column("checkpoint_ns", sa.String(length=255), server_default="", nullable=False),
        sa.Column("checkpoint_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("task_path", sa.String(length=255), server_default="", nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(length=255), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=True),
        sa.Column("blob", sa.LargeBinary(), nullable=False),
        _created_at(),
        *_scope_columns("agent_checkpoint_writes"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_checkpoint_writes")),
        sa.UniqueConstraint(
            "run_id",
            "checkpoint_ns",
            "checkpoint_id",
            "task_id",
            "idx",
            name="uq_agent_checkpoint_writes_run_ns_checkpoint_task_idx",
        ),
    )
    op.create_index("ix_agent_checkpoint_writes_case_id", "agent_checkpoint_writes", ["case_id"])
    op.create_index(
        "ix_agent_checkpoint_writes_tenant_id", "agent_checkpoint_writes", ["tenant_id"]
    )

    # --- case and tenant from the run, and the tenant policy ----------------------------------
    op.execute(FUNCTION)
    for table in RLS_TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_set_case_and_tenant BEFORE INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION set_case_and_tenant_from_run()"
        )
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({RULE}) WITH CHECK ({RULE})")


def downgrade() -> None:
    for table in reversed(RLS_TABLES):
        op.execute(f"DROP POLICY tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"DROP TRIGGER {table}_set_case_and_tenant ON {table}")
    op.execute("DROP FUNCTION set_case_and_tenant_from_run()")

    op.drop_table("agent_checkpoint_writes")
    op.drop_table("agent_checkpoints")
    op.drop_table("agent_tool_calls")

    op.drop_index("ix_agent_runs_tenant_id", table_name="agent_runs")
    op.drop_index("ix_agent_runs_case_id", table_name="agent_runs")
    op.drop_constraint(op.f("fk_agent_runs_tenant_id_tenants"), "agent_runs", type_="foreignkey")
    op.drop_constraint(op.f("fk_agent_runs_case_id_cases"), "agent_runs", type_="foreignkey")
    op.drop_column("agent_runs", "tenant_id")
    op.drop_column("agent_runs", "case_id")
    op.drop_constraint(op.f("ck_agent_runs_tokens_non_negative"), "agent_runs", type_="check")
    op.drop_column("agent_runs", "output_tokens")
    op.drop_column("agent_runs", "input_tokens")
    # Rows with a new agent name cannot exist under the old CHECK.
    old = ", ".join(f"'{a}'" for a in OLD_AGENTS)
    op.execute(f"DELETE FROM agent_runs WHERE agent NOT IN ({old})")
    op.drop_constraint(op.f("ck_agent_runs_agent"), "agent_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_agent_runs_agent"),
        "agent_runs",
        "agent IN (" + ", ".join(f"'{a}'" for a in OLD_AGENTS) + ")",
    )
