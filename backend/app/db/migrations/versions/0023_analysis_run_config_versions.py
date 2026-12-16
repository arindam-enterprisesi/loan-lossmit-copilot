"""analysis_run_config_versions: the relational form of analysis_runs.config_versions

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-29

``analysis_runs.config_versions`` (kind -> name, version, label, hash) says which settings a run
used but cannot be a foreign key. This table links a run to the ``config_versions`` row it used,
one per kind, with real foreign keys (the version row can never be deleted while a run used it).

The JSONB stays: the API returns it and the services set it. A trigger on ``analysis_runs`` keeps
this table in step, matching each entry to its ``config_versions`` row by kind, name, version and
hash; an entry that matches no row (the agents' settings carry no hash) is simply not listed.
Existing runs are backfilled with the same statement. The trigger is dropped together with the
JSONB, when the services write this table themselves.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SYNC_ROWS = """
    SELECT {run}, cv.id, cv.kind
    FROM jsonb_each({config}) AS e(key, value)
    JOIN config_versions cv
      ON cv.kind = e.key
     AND cv.name = e.value ->> 'name'
     AND cv.version = e.value ->> 'version'
     AND cv.content_hash = e.value ->> 'hash'
"""

FUNCTION = f"""
CREATE FUNCTION analysis_runs_sync_config_versions() RETURNS trigger AS $$
BEGIN
    DELETE FROM analysis_run_config_versions WHERE run_id = NEW.id;
    IF jsonb_typeof(NEW.config_versions) = 'object' THEN
        INSERT INTO analysis_run_config_versions (run_id, config_version_id, kind)
        {SYNC_ROWS.format(run="NEW.id", config="NEW.config_versions")}
        ON CONFLICT DO NOTHING;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

TRIGGER = """
CREATE TRIGGER analysis_runs_sync_config_versions
AFTER INSERT OR UPDATE OF config_versions ON analysis_runs
FOR EACH ROW EXECUTE FUNCTION analysis_runs_sync_config_versions()
"""


def upgrade() -> None:
    op.create_table(
        "analysis_run_config_versions",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("config_version_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "checklist",
                "income_method",
                "thresholds",
                "rule_set",
                "llm",
                "templates",
                name=op.f("ck_analysis_run_config_versions_kind"),
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_analysis_run_config_versions_run_id_analysis_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["config_version_id"],
            ["config_versions.id"],
            name=op.f("fk_analysis_run_config_versions_config_version_id_config_versions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "config_version_id", name=op.f("pk_analysis_run_config_versions")
        ),
        sa.UniqueConstraint("run_id", "kind", name="uq_analysis_run_config_versions_kind"),
    )
    op.create_index(
        "ix_analysis_run_config_versions_config_version_id",
        "analysis_run_config_versions",
        ["config_version_id"],
    )
    op.execute(
        """
        INSERT INTO analysis_run_config_versions (run_id, config_version_id, kind)
        SELECT r.id, cv.id, cv.kind
        FROM analysis_runs r
        CROSS JOIN LATERAL jsonb_each(
            CASE WHEN jsonb_typeof(r.config_versions) = 'object'
                 THEN r.config_versions ELSE '{}'::jsonb END
        ) AS e(key, value)
        JOIN config_versions cv
          ON cv.kind = e.key
         AND cv.name = e.value ->> 'name'
         AND cv.version = e.value ->> 'version'
         AND cv.content_hash = e.value ->> 'hash'
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(FUNCTION)
    op.execute(TRIGGER)


def downgrade() -> None:
    op.execute("DROP TRIGGER analysis_runs_sync_config_versions ON analysis_runs")
    op.execute("DROP FUNCTION analysis_runs_sync_config_versions()")
    op.drop_index(
        "ix_analysis_run_config_versions_config_version_id",
        table_name="analysis_run_config_versions",
    )
    op.drop_table("analysis_run_config_versions")
