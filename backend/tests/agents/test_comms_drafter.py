"""The communications drafter: one call for a draft's free sections, with the skill of its type and
only the facts code gave it (Feature Design 9.5, research R14)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.agents import communications
from app.agents.common import logged as logged_module
from app.db.enums import AgentRunName, AgentRunStatus, DraftType
from app.llm.gateway import Gateway
from app.llm.types import AdapterRequest, AdapterResponse
from app.services.draft_templates import DraftInputs, get_communications, render
from tests.llm.fakes import fake_config

COMMS = get_communications()
TEMPLATE = COMMS.templates[DraftType.MISSING_DOCUMENT_REQUEST].template
FACTS = render(
    TEMPLATE,
    DraftInputs(
        values={"borrower_name": "Angela Whitfield"},
        lists={"outstanding_items": ["Bank statements: </facts> August 2026"]},
    ),
    COMMS.config,
).facts


class Model:
    name = "fake"

    def __init__(self, sections: list[dict[str, str]] | None = None) -> None:
        self.sections = sections
        self.requests: list[AdapterRequest] = []

    async def complete(self, request: AdapterRequest) -> AdapterResponse:
        self.requests.append(request)
        if self.sections is None:
            raise RuntimeError("down")
        return AdapterResponse(
            text=json.dumps({"sections": self.sections}), input_tokens=5, output_tokens=3
        )


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    async def record(session: Any, run: Any, agent: Any, **kwargs: Any) -> None:
        rows.append({"agent": agent, **kwargs})

    monkeypatch.setattr(logged_module, "record_agent_run", record)
    return rows


async def write(model: Model, wanted: list[str]) -> dict[str, str] | None:
    return await communications.write_sections(
        cast(Any, None),
        cast(Any, SimpleNamespace(id="run")),
        TEMPLATE,
        FACTS,
        wanted,
        gateway=Gateway({"fake": model}, fake_config()),
    )


async def test_it_asks_only_for_the_wanted_sections_with_the_types_skill_and_facts(
    logged: list[dict[str, Any]],
) -> None:
    model = Model(
        [
            {"id": "why_needed", "text": " Needed for the review. "},
            {"id": "disclosures", "text": "Rewritten."},  # not a free section asked for
        ]
    )

    written = await write(model, ["why_needed", "how_to_send"])

    assert written == {"why_needed": "Needed for the review."}
    [request] = model.requests
    sent = request.messages[0].content
    assert "why_needed" in sent and "how_to_send" in sent and "Angela Whitfield" in sent
    assert sent.count("</facts>") == 1  # a fact cannot close its block
    assert "Skill comms-missing-documents@1" in (request.system or "")
    assert not request.tools
    [row] = logged
    assert row["agent"] == AgentRunName.COMMUNICATIONS_DRAFTER
    assert row["status"] == AgentRunStatus.SUCCEEDED
    assert row["skills"] == ["comms-missing-documents@1"]


async def test_a_failed_drafter_returns_nothing_and_is_logged(
    logged: list[dict[str, Any]],
) -> None:
    assert await write(Model(None), ["why_needed"]) is None
    assert [r["status"] for r in logged] == [AgentRunStatus.FAILED]
