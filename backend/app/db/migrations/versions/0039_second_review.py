"""second review: whose sign-off a record is, a return, and what the person saw

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-03

Second review (specs/002-lm-agent-pipeline).

``sign_offs`` gains ``stage`` (first or second reviewer), ``outcome`` (reviewed or returned),
``basis_fingerprint`` (the effective waterfall the person saw; null for underwriting) and
``second_reasons`` (on a first sign-off: why a second review is needed, and the settings that said
so). A return is the second reviewer's and needs a note. Earlier rows read as first reviews.

Downgrade deletes the second reviewer's rows, which could not otherwise be told from first
reviews, and removes the columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VALUES = {"stage": ("first", "second"), "outcome": ("reviewed", "returned")}
RETURN_RULE = "outcome <> 'returned' OR (stage = 'second' AND btrim(coalesce(note, '')) <> '')"


def upgrade() -> None:
    for column, values in VALUES.items():
        op.add_column(
            "sign_offs",
            sa.Column(column, sa.String(32), server_default=values[0], nullable=False),
        )
        listed = ", ".join(f"'{v}'" for v in values)
        op.create_check_constraint(
            op.f(f"ck_sign_offs_{column}"), "sign_offs", f"{column} IN ({listed})"
        )
    op.add_column("sign_offs", sa.Column("basis_fingerprint", sa.String(64), nullable=True))
    op.add_column("sign_offs", sa.Column("second_reasons", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(
        op.f("ck_sign_offs_return_is_the_seconds_with_a_note"), "sign_offs", RETURN_RULE
    )


def downgrade() -> None:
    op.execute("DELETE FROM sign_offs WHERE stage = 'second'")
    for name in ("return_is_the_seconds_with_a_note", *VALUES):
        op.drop_constraint(op.f(f"ck_sign_offs_{name}"), "sign_offs", type_="check")
    for column in ("second_reasons", "basis_fingerprint", "outcome", "stage"):
        op.drop_column("sign_offs", column)
