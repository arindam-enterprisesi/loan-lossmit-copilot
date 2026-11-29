"""SQLAlchemy declarative base. Models arrive in their own PR with the first migration."""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Stable constraint names keep Alembic autogenerate and later migrations predictable.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# The replicated SAP FS-CML tables live in their own Postgres schema so SAP names (VDARL, BKPF ...)
# never mix with the copilot's tables. Only ``app.services.sap_sync`` may write to them.
SAP_SCHEMA = "sap"


class SapBase(DeclarativeBase):
    metadata = MetaData(schema=SAP_SCHEMA, naming_convention=NAMING_CONVENTION)
