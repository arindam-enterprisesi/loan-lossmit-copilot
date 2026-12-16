"""Column helpers shared by the models."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

TIMESTAMPTZ = sa.DateTime(timezone=True)


def enum_type(enum_cls: type[StrEnum], name: str) -> sa.Enum:
    """VARCHAR + CHECK column type storing the enum's *values* (not its member names).

    ``name`` names the CHECK constraint, so it must be unique within a table.
    """
    return sa.Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda members: [m.value for m in members],
    )


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        sa.Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=sa.text("gen_random_uuid()"),
    )


def created_at_column(**kwargs: Any) -> Mapped[datetime]:
    return mapped_column(TIMESTAMPTZ, server_default=sa.func.now(), nullable=False, **kwargs)


def currency_code_column() -> Mapped[str]:
    """ISO 4217 currency of a table's money columns. The demo is USD, so that is the default."""
    return mapped_column(sa.String(3), default="USD", server_default="USD")


def currency_check() -> sa.CheckConstraint:
    return sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_code_format")


def tenant_id_column() -> Mapped[uuid.UUID | None]:
    """The tenant (lender) a row belongs to. Filled from the row's case by a trigger."""
    return mapped_column(
        sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=True, index=True
    )
