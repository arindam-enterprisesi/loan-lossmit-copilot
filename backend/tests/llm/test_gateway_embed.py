"""Embedding calls through the gateway: validated, logged without text, rebuilt on new settings."""

import json
import logging
from typing import Any

import pytest

from app.llm.config import LLMConfig
from app.llm.embeddings import Embedder
from app.llm.gateway import Gateway, GatewayError
from tests.llm.fakes import fake_config
from tests.rag.fakes import FakeEmbeddings, embedding_config, meaning_gateway

TEXTS = ["a passage about pay stubs", "a passage about large deposits"]


async def test_documents_get_one_vector_each() -> None:
    fake = FakeEmbeddings()
    result = await meaning_gateway(fake).embed("embed_passages", TEXTS, kind="documents")
    assert len(result.vectors) == 2
    assert (result.provider, result.model, result.dimension) == ("fake", "fake-embed", 1024)
    assert fake.documents == TEXTS and fake.queries == []


async def test_a_query_is_exactly_one_text() -> None:
    fake = FakeEmbeddings()
    gateway = meaning_gateway(fake)
    result = await gateway.embed("embed_query", ["how recent?"], kind="query")
    assert len(result.vectors) == 1 and fake.queries == ["how recent?"]
    for texts in ([], ["one", "two"]):
        with pytest.raises(ValueError, match="exactly one"):
            await gateway.embed("embed_query", texts, kind="query")
    assert fake.calls == 1


async def test_a_provider_failure_is_a_gateway_error_without_its_message() -> None:
    fake = FakeEmbeddings()
    fake.fail = RuntimeError("secret detail: how recent must a pay stub be")
    with pytest.raises(GatewayError) as info:
        await meaning_gateway(fake).embed("embed_query", ["how recent?"], kind="query")
    assert "RuntimeError" in info.value.reason
    assert "secret detail" not in str(info.value)
    assert info.value.__cause__ is None


async def test_a_wrong_dimension_is_a_gateway_error() -> None:
    fake = FakeEmbeddings(dimension=8)
    with pytest.raises(GatewayError, match="EmbeddingError"):
        await meaning_gateway(fake).embed("embed_passages", TEXTS, kind="documents")


async def test_no_embeddings_section_is_a_gateway_error() -> None:
    with pytest.raises(GatewayError, match="embeddings"):
        await Gateway({}, fake_config()).embed("embed_query", ["q"], kind="query")


async def test_the_embedder_is_built_once_and_again_when_the_settings_change() -> None:
    fake = FakeEmbeddings()
    current: list[LLMConfig] = [embedding_config()]
    built: list[str] = []

    def factory(settings: Any) -> Embedder:
        built.append(settings.model)
        return Embedder(settings, {"fake": lambda _: fake})

    gateway = Gateway({}, lambda: current[0], embedder_factory=factory)
    await gateway.embed("embed_query", ["q"], kind="query")
    await gateway.embed("embed_query", ["q"], kind="query")
    assert built == ["fake-embed"]
    current[0] = embedding_config(model="fake-embed-2")
    result = await gateway.embed("embed_query", ["q"], kind="query")
    assert built == ["fake-embed", "fake-embed-2"] and result.model == "fake-embed-2"


@pytest.mark.parametrize("fail", [False, True])
async def test_the_call_log_holds_facts_and_never_text(
    fail: bool, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeEmbeddings()
    if fail:
        fake.fail = RuntimeError(TEXTS[0])
    with caplog.at_level(logging.INFO):
        try:
            await meaning_gateway(fake).embed("embed_passages", TEXTS, kind="documents")
        except GatewayError:
            assert fail
    record = next(r for r in caplog.records if r.name == "app.llm.calls")
    fields = json.loads(record.getMessage())
    assert fields["task"] == "embed_passages"
    assert (fields["provider"], fields["model"]) == ("fake", "fake-embed")
    assert (fields["count"], fields["dimension"]) == (2, 1024)
    assert fields["success"] is not fail and fields["latency_ms"] >= 0
    for text in TEXTS:
        assert text not in caplog.text
