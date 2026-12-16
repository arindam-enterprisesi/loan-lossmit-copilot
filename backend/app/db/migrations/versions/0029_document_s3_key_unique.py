"""documents.s3_key is unique

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-29

Two documents can never share a stored file: every upload gets its own S3 key, so the key is the
document's storage identity and now says so. The content hash (``sha256``) deliberately stays
NOT unique: the Document Intelligence design accepts a repeated file and flags it ("Keep it
anyway?", DI-W206) instead of refusing it, and ``Document`` and its tests rely on that.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_unique_constraint("uq_documents_s3_key", "documents", ["s3_key"])


def downgrade() -> None:
    op.drop_constraint("uq_documents_s3_key", "documents", type_="unique")
