"""POST /guidelines/ask and feedback (Feature Design 5.7), with a fake model behind the gateway."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import Role
from app.db.models import AuditEvent
from app.db.seed import case_id, seed
from app.llm import gateway as gateway_module
from app.llm.gateway import Gateway
from app.llm.types import AdapterResponse
from app.rag import meaning
from app.rag.store import RagStore, build_store
from app.rag.vectors import MemoryVectorRepository
from tests.db.conftest import auth_headers
from tests.llm.fakes import FakeAdapter, fake_config
from tests.rag.fakes import FakeEmbeddings, meaning_gateway

DANIEL = case_id("Daniel Reyes — purchase")
ANGELA = case_id("Angela Whitfield — hardship")


@pytest.fixture(autouse=True)
async def seeded(session: AsyncSession) -> None:
    await seed(session, "demo-pass")


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeAdapter]:
    adapter = FakeAdapter([])
    monkeypatch.setattr(
        gateway_module, "_default_gateway", Gateway({"fake": adapter}, fake_config())
    )
    yield adapter


def answer_body(*sentences: dict[str, Any], facts: list[str] | None = None) -> AdapterResponse:
    body = {
        "status": "answered",
        "sentences": list(sentences),
        "comparison": None,
        "facts_to_check": facts or [],
    }
    return AdapterResponse(text=json.dumps(body), input_tokens=500, output_tokens=100)


async def test_a_cited_answer_and_its_audit_record(
    client: httpx.AsyncClient, session: AsyncSession, model: FakeAdapter
) -> None:
    model.responses.append(
        answer_body(
            {
                "text": "Overtime may be used with a history of receipt.",
                "citations": [1],
                "quote": None,
            }
        )
    )
    response = await client.post(
        "/api/v1/guidelines/ask",
        json={"question": "How is overtime income evaluated?", "source_set": "all"},
        headers=auth_headers(Role.UNDERWRITER),
    )

    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["status"] == "answered"
    assert answer["citations"][0]["marker"] == 1
    assert answer["passages"][0]["label"] == "illustrative"
    assert answer["removed_sentences"] == 0
    event = await session.scalar(
        sa.select(AuditEvent).where(AuditEvent.action == "guideline.asked")
    )
    assert event is not None and event.after["status"] == "answered"
    assert event.after["retrieved"]  # the passages and scores are kept (Feature Design 5.6)

    feedback = await client.post(
        f"/api/v1/guidelines/answers/{answer['id']}/feedback",
        json={"rating": "helpful"},
        headers=auth_headers(Role.UNDERWRITER),
    )
    assert feedback.status_code == 204
    unknown = await client.post(
        "/api/v1/guidelines/answers/00000000-0000-0000-0000-000000000000/feedback",
        json={"rating": "helpful"},
        headers=auth_headers(Role.UNDERWRITER),
    )
    assert unknown.status_code == 404


async def test_no_supporting_passage_calls_no_model(
    client: httpx.AsyncClient, model: FakeAdapter
) -> None:
    response = await client.post(
        "/api/v1/guidelines/ask",
        json={"question": "What are the requirements for jumbo loans?"},
        headers=auth_headers(Role.LOSS_MITIGATION),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "no_support"
    assert model.requests == []


async def test_a_borrower_name_in_the_question_does_not_hide_the_passages(
    client: httpx.AsyncClient, model: FakeAdapter
) -> None:
    model.responses.append(
        answer_body(
            {
                "text": "Overtime may be used with a history of receipt.",
                "citations": [1],
                "quote": None,
            }
        )
    )
    typed = "How is overtime income evaluated for Angela Whitefield?"  # the case says Whitfield
    response = await client.post(
        "/api/v1/guidelines/ask",
        json={"question": typed, "source_set": "all", "case_id": str(ANGELA)},
        headers=auth_headers(Role.LOSS_MITIGATION),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "answered"
    # The name was left out of the search only: the model still gets the question as typed.
    assert typed in model.requests[0].messages[0].content

    # Without the case attached the name is just two words no guide uses, as before.
    plain = await client.post(
        "/api/v1/guidelines/ask",
        json={"question": typed, "source_set": "all"},
        headers=auth_headers(Role.LOSS_MITIGATION),
    )
    assert plain.json()["status"] == "no_support"


async def test_case_aware_question_sends_the_case_facts(
    client: httpx.AsyncClient, model: FakeAdapter
) -> None:
    model.responses.append(
        answer_body(
            {
                "text": "The servicer notifies the borrower whether the application is complete.",
                "citations": [1],
                "quote": None,
            },
            facts=["The date the application was received"],
        )
    )
    response = await client.post(
        "/api/v1/guidelines/ask",
        json={
            "question": "The application is missing a document. What must the servicer do?",
            "source_set": "regulation_x",
            "case_id": str(ANGELA),
        },
        headers=auth_headers(Role.LOSS_MITIGATION),
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    # Both passages are about an application that lacks information: (b) the receipt and review,
    # (c)(2)(iv) when an application counts as facially complete.
    assert answer["citations"][0]["passage_id"] in {"reg-x-1024-41.b", "reg-x-1024-41.c.2.iv"}
    assert answer["notice"] == "Not legal advice; confirm with your compliance team."
    assert answer["facts_to_check"] == ["The date the application was received"]
    assert "<case_facts>\n- Case " in model.requests[0].messages[0].content


async def test_a_case_the_role_may_not_see_is_a_404(
    client: httpx.AsyncClient, model: FakeAdapter
) -> None:
    response = await client.post(
        "/api/v1/guidelines/ask",
        json={"question": "How is overtime income evaluated?", "case_id": str(DANIEL)},
        headers=auth_headers(Role.LOSS_MITIGATION),
    )
    assert response.status_code == 404
    assert response.json()["message"] == "Case not found"


async def test_a_bad_body_is_a_422(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/guidelines/ask",
        json={"question": "x", "source_set": "nope"},
        headers=auth_headers(Role.UNDERWRITER),
    )
    assert response.status_code == 422


# --- how the passages were found --------------------------------------------------------------


@pytest.fixture
def meaning_service(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[RagStore, FakeEmbeddings]]:
    """The app's guideline store with search by meaning attached, its provider a fake."""
    base = build_store()
    store = build_store(config=base.config.model_copy(update={"retrieval": "hybrid"}))
    monkeypatch.setattr("app.rag.answer.get_rag_store", lambda: store)
    yield store, FakeEmbeddings({"": 0.9})


async def asked(client: httpx.AsyncClient, session: AsyncSession) -> tuple[Any, AuditEvent]:
    response = await client.post(
        "/api/v1/guidelines/ask",
        json={"question": "How is overtime income evaluated?"},
        headers=auth_headers(Role.UNDERWRITER),
    )
    assert response.status_code == 200, response.text
    event = await session.scalar(
        sa.select(AuditEvent).where(AuditEvent.action == "guideline.asked")
    )
    assert event is not None
    return response.json(), event


SENTENCE = {
    "text": "Overtime may be used with a history of receipt.",
    "citations": [1],
    "quote": None,
}


async def test_the_audit_record_says_how_each_passage_was_found(
    client: httpx.AsyncClient,
    session: AsyncSession,
    model: FakeAdapter,
    meaning_service: tuple[RagStore, FakeEmbeddings],
) -> None:
    store, embeddings = meaning_service
    await meaning.prepare(store, meaning_gateway(embeddings), MemoryVectorRepository())
    model.responses.append(answer_body(SENTENCE))

    answer, event = await asked(client, session)

    assert event.after["search"] == {
        "mode": "hybrid",
        "reason": None,
        "model": "fake:fake-embed",
        "settings_version": store.config.version,
        # Set when the alias and graph steps run; the tests leave them off (tests/conftest.py).
        "concepts": [],
        "links": None,
    }
    for passage in event.after["retrieved"]:
        assert {"passage_id", "found_by", "score", "similarity", "fused"} <= set(passage)
    assert "search" not in answer


async def test_with_meaning_search_failing_the_question_is_still_answered(
    client: httpx.AsyncClient,
    session: AsyncSession,
    model: FakeAdapter,
    meaning_service: tuple[RagStore, FakeEmbeddings],
) -> None:
    store, embeddings = meaning_service
    await meaning.prepare(store, meaning_gateway(embeddings), MemoryVectorRepository())
    embeddings.fail = ConnectionError("service down")
    model.responses.append(answer_body(SENTENCE))

    answer, event = await asked(client, session)

    assert answer["status"] == "answered"
    assert (event.after["search"]["mode"], event.after["search"]["reason"]) == (
        "keyword_only",
        "service_error",
    )
