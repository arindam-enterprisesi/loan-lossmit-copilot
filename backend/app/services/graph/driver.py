"""The Neo4j connection: one async driver per process, opened on first use."""

from __future__ import annotations

from functools import lru_cache

from neo4j import AsyncDriver, AsyncGraphDatabase

from app.settings import get_settings


def configured() -> bool:
    return bool(get_settings().neo4j_uri)


@lru_cache
def get_driver() -> AsyncDriver:
    settings = get_settings()
    if not settings.neo4j_uri:
        raise RuntimeError("NEO4J_URI is not set")
    return AsyncGraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value()),
        connection_timeout=5,
        # an unused relationship type (nothing supersedes anything yet) is not worth a log line
        notifications_min_severity="OFF",
    )


async def close_driver() -> None:
    if get_driver.cache_info().currsize:
        await get_driver().close()
        get_driver.cache_clear()
