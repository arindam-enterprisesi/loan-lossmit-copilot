"""Alembic environment for async SQLAlchemy (asyncpg)."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import MetaData, pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

import app.db.models  # noqa: F401  (registers every table on Base.metadata and SapBase.metadata)
from app.db.base import NAMING_CONVENTION, SAP_SCHEMA, Base, SapBase
from app.settings import get_settings

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)


class _Metadatas(list[MetaData]):
    """Both metadata objects, carrying the naming convention Alembic looks for on a single one.

    Alembic reads ``target_metadata.naming_convention`` so that constraints made by ``op`` (the
    CHECK of an ``sa.Enum``, say) get the same names as the models give them. A plain list has no
    such attribute, and every enum CHECK would silently lose its ``ck_<table>_`` name.
    """

    naming_convention = NAMING_CONVENTION


# Two metadata objects: the copilot's tables (public) and the SAP replica (schema ``sap``).
target_metadata = _Metadatas([Base.metadata, SapBase.metadata])
_SCHEMAS = {None, SAP_SCHEMA}


def _include_object(
    obj: object, name: str | None, type_: str, reflected: bool, compare_to: object
) -> bool:
    """Only look at the default schema and ``sap``; ignore anything else in the database."""
    if type_ == "table":
        return getattr(obj, "schema", None) in _SCHEMAS
    return True


def _configure(**kwargs: object) -> None:
    context.configure(
        target_metadata=target_metadata,
        include_schemas=True,
        include_object=_include_object,
        **kwargs,  # type: ignore[arg-type]
    )


def _url() -> str:
    # A URL set on the Alembic config (tests use a throwaway database) wins over settings.
    return config.get_main_option("sqlalchemy.url") or get_settings().database_url


def run_migrations_offline() -> None:
    _configure(url=_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection) -> None:
    _configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _url()
    connectable = async_engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    async with connectable.connect() as connection:
        await connection.run_sync(_do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
