"""The common mortgage layer, part 1: tenants and one identity per borrower or business partner.

SAP and the copilot both talk about the same people. ``parties`` holds one canonical row per
person or organisation; ``party_identifiers`` records every id a source system gave them (an SAP
business partner number is only unique inside its SAP client, so the identity has a ``scope``);
``party_addresses`` holds their addresses with where each came from. ``users`` stays separate:
application users are not borrowers. Nothing here replaces an SAP or AI table; the SAP rows stay
in schema ``sap``.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import PartyType
from app.db.models._common import created_at_column, enum_type, uuid_pk


class Tenant(Base):
    """An enterprise customer (a lender). Not an SAP client, company code or source system."""

    __tablename__ = "tenants"
    __table_args__ = (sa.CheckConstraint("btrim(name) <> ''", name="name_not_blank"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(200), unique=True)
    created_at: Mapped[datetime] = created_at_column()


class Party(Base):
    __tablename__ = "parties"
    __table_args__ = (
        sa.CheckConstraint("btrim(full_name) <> ''", name="full_name_not_blank"),
        sa.Index("ix_parties_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=True
    )
    party_type: Mapped[PartyType] = mapped_column(enum_type(PartyType, "party_type"))
    first_name: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    last_name: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    full_name: Mapped[str] = mapped_column(sa.Text)
    date_of_birth: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id"), nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = created_at_column()


class PartyIdentifier(Base):
    """An id that a source system gave a party. The same id never maps to two parties."""

    __tablename__ = "party_identifiers"
    __table_args__ = (
        sa.UniqueConstraint(
            "source_system",
            "identifier_type",
            "scope",
            "identifier_value",
            name="uq_party_identifiers_identity",
        ),
        sa.CheckConstraint(
            "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'",
            name="source_record_key_is_object",
        ),
        sa.Index("ix_party_identifiers_party_id", "party_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    party_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("parties.id", ondelete="RESTRICT"))
    # The originating system (an SAP instance or "copilot"), and the table the id came from.
    source_system: Mapped[str] = mapped_column(sa.String(64))
    source_table: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    # The source's own key, for example {"client": "100", "partner": "1000000123"}.
    source_record_key: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    identifier_type: Mapped[str] = mapped_column(sa.String(32))
    # Where the id is unique: the SAP client, so partner 1000000123 in client 100 and in client
    # 200 are different people. Empty when the id is unique across the source system.
    scope: Mapped[str] = mapped_column(sa.String(64), default="", server_default="")
    identifier_value: Mapped[str] = mapped_column(sa.String(128))
    created_at: Mapped[datetime] = created_at_column()


class PartyAddress(Base):
    __tablename__ = "party_addresses"
    __table_args__ = (
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
            name="valid_to_not_before_valid_from",
        ),
        sa.CheckConstraint(
            "country_code IS NULL OR country_code ~ '^[A-Z]{2,3}$'", name="country_code_format"
        ),
        sa.CheckConstraint(
            "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'",
            name="source_record_key_is_object",
        ),
        sa.Index("ix_party_addresses_party_id", "party_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    party_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("parties.id", ondelete="RESTRICT"))
    address_type: Mapped[str] = mapped_column(sa.String(32), default="standard")
    address_line_1: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    address_line_2: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    city: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    state: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    country_code: Mapped[str | None] = mapped_column(sa.String(3), nullable=True)
    valid_from: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    valid_to: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    source_system: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    source_table: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    source_record_key: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = created_at_column()
