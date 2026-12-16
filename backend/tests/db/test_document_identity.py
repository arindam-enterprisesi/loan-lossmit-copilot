"""C11: a document's storage key is unique; its content hash is not (migration 0029).

A repeated file is accepted and flagged (DI-W206), never refused, so ``sha256`` must stay free to
repeat. The S3 key is what identifies the stored file, so two documents may not share one.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.db.conftest import expect_db_error

INSERT = (
    "INSERT INTO documents (case_id, file_name, s3_key, sha256, mime, size_bytes) "
    "VALUES (:c, :n, :k, :h, 'application/pdf', 1)"
)


async def test_two_documents_cannot_share_a_stored_file(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    await conn.execute(
        sa.text(INSERT), {"c": case_id, "n": "a.pdf", "k": "k/one.pdf", "h": "a" * 64}
    )
    await expect_db_error(conn, INSERT, c=case_id, n="b.pdf", k="k/one.pdf", h="b" * 64)


async def test_the_same_content_can_be_uploaded_again_in_the_same_case(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    """A duplicate is flagged, not refused: same hash, same case, different stored file."""
    for name, key in (("a.pdf", "k/one.pdf"), ("copy.pdf", "k/two.pdf")):
        await conn.execute(sa.text(INSERT), {"c": case_id, "n": name, "k": key, "h": "a" * 64})
    count = (await conn.execute(sa.text("SELECT count(*) FROM documents"))).scalar_one()
    assert count == 2
