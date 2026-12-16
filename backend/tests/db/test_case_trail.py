"""The case trail read from a real Postgres run: Angela's whole loss mitigation story (models are
fakes, everything else is the real code), then the trail built from what it stored."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.llm.checks import decision_words
from app.services.graph import trace_builder, trace_reader, trace_walk
from tests.db.conftest import FakeQueue
from tests.db.lm_pipeline_helpers import ANGELA
from tests.db.test_lm_traceability import full_run

Factory = async_sessionmaker[AsyncSession]


async def angela_trail(
    client: httpx.AsyncClient, session: AsyncSession, factory: Factory, queue: FakeQueue
) -> trace_builder.Trace:
    await full_run(client, session, factory, queue)
    return trace_builder.build(await trace_reader.read_case(session, str(ANGELA)))


async def test_the_trail_reaches_the_settings_the_prompt_the_passages_and_the_sign_off(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    trail = await angela_trail(docs_client, session, session_factory, fake_queue)
    by_label: dict[str, list[dict[str, Any]]] = {}
    for node in trail.nodes:
        by_label.setdefault(node["label"], []).append(node)

    assert by_label["Case"][0]["props"]["pillar"] == "loss_mitigation"
    kinds = {c["props"]["kind"] for c in by_label["ConfigVersion"]}
    assert "rule_set" in kinds and "hardship" in kinds
    assert not trail.skipped.get("config_version"), trail.skipped
    assert any(a["props"].get("prompt_id") for a in by_label["AgentRun"])
    passages = {p["id"] for p in by_label["CitedPassage"]}
    assert any(p.startswith(("reg-x-1024-41", "sample-investor-a-v1")) for p in passages), passages
    sign = by_label["SignOff"][0]["props"]
    assert sign["stage"] == "first" and sign["outcome"] == "reviewed"
    assert {n["props"]["action"] for n in by_label.get("Event", [])} >= {"report.signed_off"}

    # why: a waterfall option rests on its passage and the rule set its run used
    option = by_label["Waterfall"][0]["id"]
    steps = trace_walk.why(trail, option)
    assert any(s.label == "CitedPassage" for s in steps)
    assert any(s.label == "ConfigVersion" and s.props["kind"] == "rule_set" for s in steps)
    # and the report it sits in was signed off by a person
    report = by_label["Report"][0]["id"]
    people = trace_walk.sign_offs(trail, [report])
    assert [p["kind"] for p in people] == ["SignOff"]


async def test_nothing_of_the_borrower_or_the_figures_reaches_the_trail(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    trail = await angela_trail(docs_client, session, session_factory, fake_queue)
    dump = json.dumps({"nodes": trail.nodes, "links": trail.links}, default=str)
    for private in ("Angela", "Whitfield", "16,310", "13,893", "2,417", "Seen beside the file"):
        assert private not in dump, private
    words: list[str] = []
    for item in [*trail.nodes, *trail.links]:
        for key, value in item["props"].items():
            words += decision_words(f"{key} {value}")
    assert words == []


async def test_a_case_that_does_not_exist_is_reported(session: AsyncSession) -> None:
    with pytest.raises(trace_reader.CaseNotFound):
        await trace_reader.read_case(session, "LM-9999")
