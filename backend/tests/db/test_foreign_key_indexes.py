"""C9: every foreign key column is indexed, except the "who did it" columns (migration 0026).

Without an index, a cascade from the parent (deleting a case or a document) scans the child table
and "everything for this case" is slow. The columns that only record who did something point at
``users``, which is never deleted and never filtered by, so they are exempt.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

ACTOR_COLUMNS = {
    "created_by",
    "updated_by",
    "reviewed_by",
    "resolved_by",
    "confirmed_by",
    "decided_by",
    "signed_by",
    "overridden_by",
    "verified_by",
    "accepted_by",
    "actor_id",
    "closed_by",
    "raised_by",
    "recorded_by",
    "released_by",
    "sent_by",
    "set_aside_by",
    "submitted_by",
    "uploaded_by",
    "by",  # draft_actions: who reviewed or recorded a release
}

UNINDEXED = """
SELECT cl.relname AS table_name, ref.relname AS referenced,
       (SELECT string_agg(a.attname, ',' ORDER BY k.ord)
          FROM unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord)
          JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum) AS columns
FROM pg_constraint con
JOIN pg_class cl ON cl.oid = con.conrelid
JOIN pg_class ref ON ref.oid = con.confrelid
JOIN pg_namespace n ON n.oid = cl.relnamespace
WHERE con.contype = 'f' AND n.nspname = 'public'
  AND NOT EXISTS (
        SELECT 1 FROM pg_index i
        WHERE i.indrelid = con.conrelid
          AND (string_to_array(i.indkey::text, ' ')::int2[])[1] = con.conkey[1])
"""


async def test_every_foreign_key_column_leads_an_index_unless_it_only_says_who(
    conn: AsyncConnection,
) -> None:
    rows = await conn.execute(sa.text(UNINDEXED))
    missing = [
        f"{r.table_name}({r.columns})"
        for r in rows
        if not (r.referenced == "users" and r.columns in ACTOR_COLUMNS)
    ]
    assert missing == [], (
        f"add an index (or, for a who-did-it column, name it in ACTOR_COLUMNS): {missing}"
    )
