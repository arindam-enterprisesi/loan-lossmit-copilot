"""flags: real foreign keys for a flag's subject (document_id, field_id, run_id)

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-29

A flag points at its subject with ``entity_type`` and ``entity_id``, which cannot be a foreign
key because the type varies. Three nullable columns now carry the same subject as real foreign
keys: ``document_id`` and ``field_id`` for document and field flags, and ``run_id`` for the
analysis checks (``asset_check``, ``budget_check``, ``credit_check``, ``income_check``), whose
``entity_id`` is a derived id that is no row; the run they came from is in their evidence.

``entity_type`` and ``entity_id`` stay (the unique key and the code use them). A CHECK keeps a
filled column in agreement with ``entity_type``. Existing flags are backfilled where the row they
point at still exists. ``flags.raise_flag`` fills the columns for new flags.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SUBJECT_CHECK = (
    "(document_id IS NULL OR entity_type = 'document') "
    "AND (field_id IS NULL OR entity_type = 'field') "
    "AND (run_id IS NULL OR entity_type NOT IN ('document', 'field'))"
)


def upgrade() -> None:
    for column in ("document_id", "field_id", "run_id"):
        op.add_column("flags", sa.Column(column, sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_flags_document_id_documents"),
        "flags",
        "documents",
        ["document_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        op.f("fk_flags_field_id_fields"),
        "flags",
        "fields",
        ["field_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        op.f("fk_flags_run_id_analysis_runs"),
        "flags",
        "analysis_runs",
        ["run_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_flags_document_id", "flags", ["document_id"])
    op.create_index("ix_flags_field_id", "flags", ["field_id"])
    op.create_index("ix_flags_run_id", "flags", ["run_id"])

    op.execute(
        "UPDATE flags f SET document_id = d.id FROM documents d "
        "WHERE f.entity_type = 'document' AND d.id = f.entity_id"
    )
    op.execute(
        "UPDATE flags f SET field_id = x.id FROM fields x "
        "WHERE f.entity_type = 'field' AND x.id = f.entity_id"
    )
    # Compared as text, so a run_id that is not a uuid is simply skipped.
    op.execute(
        "UPDATE flags f SET run_id = r.id FROM analysis_runs r "
        "WHERE f.entity_type NOT IN ('document', 'field') "
        "AND r.id::text = f.evidence ->> 'run_id'"
    )
    op.create_check_constraint(op.f("ck_flags_subject_matches_entity_type"), "flags", SUBJECT_CHECK)


def downgrade() -> None:
    op.drop_constraint(op.f("ck_flags_subject_matches_entity_type"), "flags", type_="check")
    op.drop_index("ix_flags_run_id", table_name="flags")
    op.drop_index("ix_flags_field_id", table_name="flags")
    op.drop_index("ix_flags_document_id", table_name="flags")
    op.drop_constraint(op.f("fk_flags_run_id_analysis_runs"), "flags", type_="foreignkey")
    op.drop_constraint(op.f("fk_flags_field_id_fields"), "flags", type_="foreignkey")
    op.drop_constraint(op.f("fk_flags_document_id_documents"), "flags", type_="foreignkey")
    for column in ("run_id", "field_id", "document_id"):
        op.drop_column("flags", column)
