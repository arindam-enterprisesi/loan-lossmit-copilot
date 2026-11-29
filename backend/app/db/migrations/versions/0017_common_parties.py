"""common layer, part 1: tenants, parties, party_identifiers, party_addresses

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-29

One canonical row per borrower or business partner, shared by the SAP replica and the copilot.
``party_identifiers`` keeps every id a source system gave a party; the unique key includes a
``scope`` (the SAP client) because an SAP partner number is only unique inside its client.
``users`` stays separate from ``parties``. Foreign keys to parties are RESTRICT: a party that
loans or cases point at is never deleted by accident.

Columns the schema doc does not list: ``tenants`` (the doc's ``tenant_id`` needs a table to
point at), ``parties.created_by`` / ``updated_by`` / ``updated_at``, and
``party_identifiers.scope``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _created_at(name: str = "created_at") -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "tenants",
        _id(),
        sa.Column("name", sa.String(length=200), nullable=False),
        _created_at(),
        sa.CheckConstraint("btrim(name) <> ''", name=op.f("ck_tenants_name_not_blank")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenants")),
        sa.UniqueConstraint("name", name=op.f("uq_tenants_name")),
    )

    op.create_table(
        "parties",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "party_type",
            sa.Enum(
                "individual",
                "organization",
                "group",
                name=op.f("ck_parties_party_type"),
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("first_name", sa.Text(), nullable=True),
        sa.Column("last_name", sa.Text(), nullable=True),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        _created_at(),
        _created_at("updated_at"),
        sa.CheckConstraint("btrim(full_name) <> ''", name=op.f("ck_parties_full_name_not_blank")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_parties_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_parties_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_parties_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_parties")),
    )
    op.create_index("ix_parties_tenant_id", "parties", ["tenant_id"])

    op.create_table(
        "party_identifiers",
        _id(),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_table", sa.String(length=64), nullable=True),
        sa.Column("source_record_key", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("identifier_type", sa.String(length=32), nullable=False),
        sa.Column("scope", sa.String(length=64), server_default="", nullable=False),
        sa.Column("identifier_value", sa.String(length=128), nullable=False),
        _created_at(),
        sa.CheckConstraint(
            "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'",
            name=op.f("ck_party_identifiers_source_record_key_is_object"),
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_party_identifiers_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_party_identifiers")),
        sa.UniqueConstraint(
            "source_system",
            "identifier_type",
            "scope",
            "identifier_value",
            name="uq_party_identifiers_identity",
        ),
    )
    op.create_index("ix_party_identifiers_party_id", "party_identifiers", ["party_id"])

    op.create_table(
        "party_addresses",
        _id(),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("address_type", sa.String(length=32), nullable=False),
        sa.Column("address_line_1", sa.Text(), nullable=True),
        sa.Column("address_line_2", sa.Text(), nullable=True),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=True),
        sa.Column("postal_code", sa.String(length=16), nullable=True),
        sa.Column("country_code", sa.String(length=3), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=True),
        sa.Column("source_table", sa.String(length=64), nullable=True),
        sa.Column("source_record_key", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "country_code IS NULL OR country_code ~ '^[A-Z]{2,3}$'",
            name=op.f("ck_party_addresses_country_code_format"),
        ),
        sa.CheckConstraint(
            "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'",
            name=op.f("ck_party_addresses_source_record_key_is_object"),
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
            name=op.f("ck_party_addresses_valid_to_not_before_valid_from"),
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_party_addresses_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_party_addresses")),
    )
    op.create_index("ix_party_addresses_party_id", "party_addresses", ["party_id"])


def downgrade() -> None:
    op.drop_index("ix_party_addresses_party_id", table_name="party_addresses")
    op.drop_table("party_addresses")
    op.drop_index("ix_party_identifiers_party_id", table_name="party_identifiers")
    op.drop_table("party_identifiers")
    op.drop_index("ix_parties_tenant_id", table_name="parties")
    op.drop_table("parties")
    op.drop_table("tenants")
