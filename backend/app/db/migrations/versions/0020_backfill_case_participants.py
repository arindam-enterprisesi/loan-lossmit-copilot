"""backfill: parties and case_participants from cases.borrower_names

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-29

Data migration, no schema change. Every case that already has ``borrower_names`` gets one party
per distinct name and one ``case_participants`` row per party, in the order the names were
entered (``position``): the first is the primary borrower, the rest co-borrowers. Names are not
merged across cases, because the same name on two cases is not proof of the same person; the SAP
sync links a party to a business partner through ``party_identifiers`` instead.

``cases.borrower_names`` stays, and the services still read it. ``set_profile`` now keeps the
participants in step with it (app/services/case_participants.py). The column is dropped only in a
later migration, once every reader has moved.

Downgrade does nothing: the two tables are dropped by the downgrades of 0018 and 0017.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BACKFILL = """
WITH named AS (
    SELECT c.id AS case_id, c.created_by, btrim(n.name) AS name, min(n.ord) AS first_ord
    FROM cases c
    CROSS JOIN LATERAL jsonb_array_elements_text(c.borrower_names) WITH ORDINALITY AS n(name, ord)
    WHERE c.borrower_names IS NOT NULL AND btrim(n.name) <> ''
    GROUP BY c.id, c.created_by, btrim(n.name)
),
ranked AS MATERIALIZED (
    SELECT case_id, created_by, name,
           row_number() OVER (PARTITION BY case_id ORDER BY first_ord) - 1 AS position,
           gen_random_uuid() AS party_id
    FROM named
),
new_parties AS (
    INSERT INTO parties (id, party_type, full_name, created_by)
    SELECT party_id, 'individual', name, created_by FROM ranked
)
INSERT INTO case_participants (case_id, party_id, participant_role, is_primary, position)
SELECT case_id, party_id,
       CASE WHEN position = 0 THEN 'borrower' ELSE 'co_borrower' END,
       position = 0,
       position
FROM ranked
"""


def upgrade() -> None:
    op.execute(BACKFILL)


def downgrade() -> None:
    pass
