"""``rag_chunks`` (migration 0034) and preparing the guideline passages into it. The embedding
provider is a fake; the database is real.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.db.models import RagChunk
from app.llm.config import LLMConfig
from app.rag.meaning import MeaningIndex
from app.rag.sources import Passage
from app.rag.store import RagStore, build_store
from app.rag.vectors import PostgresVectorRepository
from tests.db.conftest import alembic_config, expect_db_error
from tests.rag.fakes import (
    FakeEmbeddings,
    embedding_config,
    meaning_gateway,
    vector,
)

BASE = build_store()
ALL = {pid: p for pid in BASE.passage_ids() if (p := BASE.raw(pid)) is not None}
PAY_STUB = "fnma-sg.B3-3.1-02"
INSERT = (
    "INSERT INTO rag_chunks "
    "(passage_id, part_no, source_id, section, heading, text, content_hash, embedding_model, "
    "embedding) VALUES (:p, :n, 's', 'a', 'h', 't', 'x', 'fake:m', CAST(:e AS vector))"
)
VECTOR = str(vector(0.5))


def store_with(passages: dict[str, Passage], passage_text: str = "titled") -> RagStore:
    config = BASE.config.model_copy(update={"passage_text": passage_text})
    return RagStore({s.id: s for s in BASE.source_info()}, passages, config)


@pytest.fixture
def repository(session_factory: async_sessionmaker[AsyncSession]) -> PostgresVectorRepository:
    return PostgresVectorRepository(session_factory)


async def rows(conn: AsyncConnection) -> int:
    return (await conn.execute(sa.text("SELECT count(*) FROM rag_chunks"))).scalar_one()


# --- the table --------------------------------------------------------------------------------


async def test_a_vector_of_1024_values_is_stored_and_read_back(session: AsyncSession) -> None:
    session.add(
        RagChunk(
            passage_id="s.a",
            source_id="s",
            section="a",
            heading="h",
            text="t",
            content_hash="x" * 64,
            embedding_model="fake:m",
            embedding=vector(0.5),
        )
    )
    await session.flush()
    session.expire_all()
    found = (await session.execute(sa.select(RagChunk))).scalar_one()
    assert found.part_no == 0 and found.updated_at is not None
    assert len(found.embedding) == 1024
    assert float(found.embedding[0]) == pytest.approx(0.5)


async def test_a_passage_part_is_stored_once(conn: AsyncConnection) -> None:
    await conn.execute(sa.text(INSERT), {"p": "s.a", "n": 0, "e": VECTOR})
    await conn.execute(sa.text(INSERT), {"p": "s.a", "n": 1, "e": VECTOR})
    error = await expect_db_error(conn, INSERT, p="s.a", n=0, e=VECTOR)
    assert "uq_rag_chunks_passage_id" in str(error)


async def test_part_numbers_start_at_zero(conn: AsyncConnection) -> None:
    error = await expect_db_error(conn, INSERT, p="s.a", n=-1, e=VECTOR)
    assert "ck_rag_chunks_part_no_non_negative" in str(error)


# --- preparing passages -----------------------------------------------------------------------


async def test_passages_are_embedded_once(
    conn: AsyncConnection, repository: PostgresVectorRepository
) -> None:
    fake = FakeEmbeddings()
    first = MeaningIndex(store_with(ALL), meaning_gateway(fake), repository)
    assert await first.prepare() == "ready"
    assert len(fake.documents) == len(ALL) == await rows(conn)

    second = MeaningIndex(store_with(ALL), meaning_gateway(fake), repository)
    assert await second.prepare() == "ready"
    assert len(fake.documents) == len(ALL)


async def test_a_changed_passage_is_embedded_again_and_only_it(
    conn: AsyncConnection, repository: PostgresVectorRepository
) -> None:
    fake = FakeEmbeddings()
    await MeaningIndex(store_with(ALL), meaning_gateway(fake), repository).prepare()
    changed = {**ALL, PAY_STUB: replace(ALL[PAY_STUB], text="A new rule about pay slips.")}
    await MeaningIndex(store_with(changed), meaning_gateway(fake), repository).prepare()
    assert len(fake.documents) == len(ALL) + 1
    assert fake.documents[-1].endswith("A new rule about pay slips.")
    assert await rows(conn) == len(ALL)


async def test_another_model_embeds_every_passage_again(
    conn: AsyncConnection, repository: PostgresVectorRepository
) -> None:
    fake = FakeEmbeddings()
    current: list[LLMConfig] = [embedding_config()]
    gateway = meaning_gateway(fake, config=lambda: current[0])
    await MeaningIndex(store_with(ALL), gateway, repository).prepare()
    current[0] = embedding_config(model="fake-embed-2")
    index = MeaningIndex(store_with(ALL), gateway, repository)
    assert await index.prepare() == "ready"
    assert index.model == "fake:fake-embed-2"
    assert len(fake.documents) == 2 * len(ALL)
    models = await conn.execute(sa.text("SELECT DISTINCT embedding_model FROM rag_chunks"))
    assert [r[0] for r in models] == ["fake:fake-embed-2"]


async def test_a_removed_passage_never_matches(repository: PostgresVectorRepository) -> None:
    fake = FakeEmbeddings({"| B3-3.1-02 ": 0.9})
    await MeaningIndex(store_with(ALL), meaning_gateway(fake), repository).prepare()
    fewer = {pid: p for pid, p in ALL.items() if pid != PAY_STUB}
    index = MeaningIndex(store_with(fewer), meaning_gateway(fake), repository)
    await index.prepare()
    assert await index.matches("anything", set(ALL)) == []


async def test_a_part_left_over_when_a_passage_gets_shorter_never_matches(
    conn: AsyncConnection, repository: PostgresVectorRepository
) -> None:
    fake = FakeEmbeddings({"zebra": 0.9})
    two = replace(ALL[PAY_STUB], text="First sentence. Second sentence about a zebra.")
    index = MeaningIndex(
        store_with({PAY_STUB: two}, "sentences"), meaning_gateway(fake), repository
    )
    await index.prepare()
    assert [pid for pid, _ in await index.matches("q", {PAY_STUB})] == [PAY_STUB]

    one = replace(two, text="First sentence.")
    index = MeaningIndex(
        store_with({PAY_STUB: one}, "sentences"), meaning_gateway(fake), repository
    )
    await index.prepare()
    assert await rows(conn) == 2  # the old second part is left in the table
    assert await index.matches("q", {PAY_STUB}) == []


def test_two_processes_preparing_at_once_embed_each_passage_once(fresh_db_url: str) -> None:
    """The API and the worker start together: committed transactions, a real lock."""
    command.upgrade(alembic_config(fresh_db_url), "head")
    fake = FakeEmbeddings()
    fake.delay = 0.3  # long enough for the second preparation to arrive meanwhile

    async def both() -> tuple[list[str], int]:
        engine = create_async_engine(fresh_db_url, poolclass=NullPool)
        try:
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            states = await asyncio.gather(
                *(
                    MeaningIndex(
                        store_with(ALL), meaning_gateway(fake), PostgresVectorRepository(sessions)
                    ).prepare()
                    for _ in range(2)
                )
            )
            async with engine.connect() as connection:
                return list(states), await rows(connection)
        finally:
            await engine.dispose()

    states, stored = asyncio.run(both())
    assert states == ["ready", "ready"]
    assert len(fake.documents) == len(ALL) == stored
