"""lender_view_calculations: the relational form of lender_views.calculation_ids

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-29

``lender_views.calculation_ids`` is an array of uuids, which cannot be a foreign key. This table
holds the same list as rows (view, calculation, position), with real foreign keys to both. Existing
views are backfilled in array order (an id with no calculation is skipped). The array stays and the
services still read it; they now also write this table. The array is dropped only once every
reader has moved.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "lender_view_calculations",
        sa.Column("lender_view_id", sa.Uuid(), nullable=False),
        sa.Column("calculation_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_lender_view_calculations_position_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["lender_view_id"],
            ["lender_views.id"],
            name=op.f("fk_lender_view_calculations_lender_view_id_lender_views"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["calculation_id"],
            ["calculations.id"],
            name=op.f("fk_lender_view_calculations_calculation_id_calculations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "lender_view_id", "calculation_id", name=op.f("pk_lender_view_calculations")
        ),
        sa.UniqueConstraint(
            "lender_view_id", "position", name="uq_lender_view_calculations_position"
        ),
    )
    op.create_index(
        "ix_lender_view_calculations_calculation_id",
        "lender_view_calculations",
        ["calculation_id"],
    )
    op.execute(
        """
        INSERT INTO lender_view_calculations (lender_view_id, calculation_id, position)
        SELECT lv.id, u.calculation_id, row_number() OVER (
                   PARTITION BY lv.id ORDER BY u.ord) - 1
        FROM lender_views lv
        CROSS JOIN LATERAL unnest(lv.calculation_ids) WITH ORDINALITY AS u(calculation_id, ord)
        JOIN calculations c ON c.id = u.calculation_id
        """
    )


def downgrade() -> None:
    op.drop_index(
        "ix_lender_view_calculations_calculation_id", table_name="lender_view_calculations"
    )
    op.drop_table("lender_view_calculations")
