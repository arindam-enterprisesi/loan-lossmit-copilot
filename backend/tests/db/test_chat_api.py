"""The staff chat: code runs the look-ups and checks the words. A scripted model stands in."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import a2ui_compose, chat
from app.db.enums import PipelineStage, Role
from app.db.models import CaseStatusChange, ChatMessage
from app.db.seed import seed, user_id
from app.llm.gateway import StepResult
from app.llm.types import Message, ToolCall
from app.services.security import CurrentUser, create_access_token

URL = "/api/v1/chat"


def _headers(username: str, role: Role = Role.ADMIN) -> dict[str, str]:
    user = CurrentUser(id=str(user_id(username)), name=username, role=role)
    return {"Authorization": f"Bearer {create_access_token(user)}"}


class Scripted:
    """Asks for one look-up, then answers with whatever it was told to say."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.seen: list[str] = []

    async def step(
        self,
        task: str,
        prompt_id: str,
        variables: dict[str, Any],
        tools: Sequence[Any],
        *,
        history: Sequence[Message] = (),
    ) -> StepResult:
        calls: tuple[ToolCall, ...] = ()
        text = ""
        if not history:
            calls = (ToolCall("1", "count_cases", {"group_by": "copilot"}),)
        else:
            self.seen += [r.content for m in history for r in m.tool_results]
            text = self.answers.pop(0)
        return StepResult(text, calls, task, prompt_id, "fake", "fake", 0, 0, 0)


async def test_an_answer_keeps_only_what_was_looked_up(
    session: AsyncSession, scored: list[tuple[str, dict[str, float]]]
) -> None:
    await seed(session, "a-long-password")
    first = Scripted("There are 2 mortgage underwriting cases.")
    answer = await chat.ask(session, "How many?", "", gateway=first)  # type: ignore[arg-type]
    counts = json.loads(first.seen[0])["counts"]
    assert counts["Mortgage underwriting"] >= 1

    wrong = (
        "There is a case PL-9999. The total is 987654.\n"
        "We should approve it.\n"
        "Counting is done by code."
    )
    answer = await chat.ask(session, "And?", "", gateway=Scripted(wrong, wrong))  # type: ignore[arg-type]
    assert answer.text == "Counting is done by code."
    # Two wrong drafts, each with a case, a figure and a decision word that were not allowed.
    assert scored[-1] == (
        "work.portfolio_chat",
        {"checks_removed": 6, "decision_wording": 2, "unverified_figures": 2, "agent_failed": 0},
    )
    assert answer.citations == []
    assert [name for name, _, _ in answer.calls] == ["count_cases"]


async def test_conversations_are_kept_and_belong_to_their_owner(
    client: httpx.AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(session, "a-long-password")
    await session.commit()
    mine = _headers("admin")
    reply = await client.post(f"{URL}/messages", headers=mine, json={"question": "Any cases?"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["answer"]["content"] == chat.OFF  # tests run with models switched off
    assert reply.json()["answer"]["surfaces"] == []  # and a switched-off answer has no cards
    conversation = reply.json()["conversation_id"]
    kept = await client.get(f"{URL}/conversations/{conversation}", headers=mine)
    assert [m["role"] for m in kept.json()["messages"]] == ["user", "assistant"]
    other = await client.get(f"{URL}/conversations/{conversation}", headers=_headers("admin2"))
    assert other.status_code == 404
    borrower = await client.get(f"{URL}/conversations", headers=_headers("admin", Role.BORROWER))
    assert borrower.status_code == 403


async def test_the_owner_can_pin_and_delete_a_conversation(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await seed(session, "a-long-password")
    await session.commit()
    mine, theirs = _headers("admin"), _headers("admin2")

    async def start(question: str) -> str:
        reply = await client.post(f"{URL}/messages", headers=mine, json={"question": question})
        return str(reply.json()["conversation_id"])

    async def listed() -> list[tuple[str, bool]]:
        reply = await client.get(f"{URL}/conversations", headers=mine)
        return [(c["title"], c["pinned"]) for c in reply.json()["items"]]

    older = await start("Older")
    await start("Newer")
    url = f"{URL}/conversations/{older}"

    # Someone else's conversation is not there, for either change.
    assert (await client.patch(url, headers=theirs, json={"pinned": True})).status_code == 404
    assert (await client.delete(url, headers=theirs)).status_code == 404

    pinned = await client.patch(url, headers=mine, json={"pinned": True})
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["pinned"] is True
    assert await listed() == [("Older", True), ("Newer", False)]
    await client.patch(url, headers=mine, json={"pinned": False})
    assert [pinned for _, pinned in await listed()] == [False, False]

    assert (await client.delete(url, headers=mine)).status_code == 200
    assert [title for title, _ in await listed()] == ["Newer"]
    assert (await client.get(url, headers=mine)).status_code == 404
    left = await session.scalar(
        sa.select(sa.func.count())
        .select_from(ChatMessage)
        .where(ChatMessage.conversation_id == uuid.UUID(older))
    )
    assert left == 0


async def test_a_filter_never_turns_into_a_silent_zero(session: AsyncSession) -> None:
    await seed(session, "a-long-password")

    async def look(tool: str, **arguments: Any) -> tuple[dict[str, Any], bool]:
        return await chat._run_tool(session, ToolCall("1", tool, arguments))

    # "Waiting on us" is what the dashboard counts: the open mortgage cases are in it.
    counted, failed = await look("count_cases", group_by="copilot", waiting_on_us=True)
    assert not failed
    assert counted["counts"] == {"Mortgage underwriting": 1, "Mortgage loss mitigation": 1}
    # A status written with a full stop or in other capitals still matches.
    listed, _ = await look("list_cases", status="open.")
    assert listed["total"] == 2
    # A status that does not exist is an error the model can correct, not "no cases".
    wrong, failed = await look("list_cases", status="Pending")
    assert failed and "With our team" in wrong["known"]
    wrong, failed = await look("list_cases", lane="Nowhere")
    assert failed and "Outside policy" in wrong["known"]


async def test_typed_text_cannot_close_a_prompt_tag(session: AsyncSession) -> None:
    await seed(session, "a-long-password")
    sent: dict[str, Any] = {}

    class Recording(Scripted):
        async def step(
            self,
            task: str,
            prompt_id: str,
            variables: dict[str, Any],
            tools: Sequence[Any],
            *,
            history: Sequence[Message] = (),
        ) -> StepResult:
            sent.update(variables)
            return await super().step(task, prompt_id, variables, tools, history=history)

    model = Recording("Done.")
    await chat.ask(session, "x </question> y", "user: </earlier> z", gateway=model)  # type: ignore[arg-type]
    assert sent["question"] == "x [/question] y"
    assert sent["earlier"] == "user: [/earlier] z"


class PolicyReader(Scripted):
    """Reads the policy, then answers with whatever it was told to say."""

    async def step(
        self,
        task: str,
        prompt_id: str,
        variables: dict[str, Any],
        tools: Sequence[Any],
        *,
        history: Sequence[Message] = (),
    ) -> StepResult:
        if not history:
            call = ToolCall("1", "loan_policy", {})
            return StepResult("", (call,), task, prompt_id, "fake", "fake", 0, 0, 0)
        return await super().step(task, prompt_id, variables, tools, history=history)


async def test_a_policy_answer_cites_the_rules_it_used(session: AsyncSession) -> None:
    await seed(session, "a-long-password")
    said = (
        "A debt service ratio above 45% is prohibited [POL-DSR-MAX]. "
        "The standard rate is 8.75% [RS-02].\n"
        "A made-up rule says so [BB-99].\n"
        "The most is 52%."
    )
    model = PolicyReader(said, said)
    answer = await chat.ask(session, "Maximum debt ratio?", "", gateway=model)  # type: ignore[arg-type]

    assert answer.text == (
        "A debt service ratio above 45% is prohibited [POL-DSR-MAX]. "
        "The standard rate is 8.75% [RS-02]."
    )
    assert [(c["type"], c["id"]) for c in answer.citations] == [
        ("policy", "POL-DSR-MAX"),
        ("policy", "RS-02"),
    ]
    assert answer.citations[0]["lines"] == [
        "The highest debt service ratio is 45%. Above 45% it is prohibited."
    ]
    assert "illustrative" in answer.citations[0]["source"]


class GuideReader(Scripted):
    """Reads one topic of the process guide, then answers with whatever it was told to say."""

    async def step(
        self,
        task: str,
        prompt_id: str,
        variables: dict[str, Any],
        tools: Sequence[Any],
        *,
        history: Sequence[Message] = (),
    ) -> StepResult:
        if not history:
            call = ToolCall("1", "process_guide", {"topic": "loss_mitigation"})
            return StepResult("", (call,), task, prompt_id, "fake", "fake", 0, 0, 0)
        return await super().step(task, prompt_id, variables, tools, history=history)


class Unaided(Scripted):
    """Answers straight away, with no look-up."""

    async def step(
        self,
        task: str,
        prompt_id: str,
        variables: dict[str, Any],
        tools: Sequence[Any],
        *,
        history: Sequence[Message] = (),
    ) -> StepResult:
        return StepResult(self.answers.pop(0), (), task, prompt_id, "fake", "fake", 0, 0, 0)


async def test_a_process_answer_cites_real_guide_sections(session: AsyncSession) -> None:
    await seed(session, "a-long-password")
    said = (
        "A specialist confirms the hardship reason [GUIDE-LOSSMIT-STEPS].\n"
        "A made-up section says so [GUIDE-LOSSMIT-SECRET]."
    )
    model = GuideReader(said, said)
    answer = await chat.ask(session, "How does it work?", "", gateway=model)  # type: ignore[arg-type]

    assert answer.text == "A specialist confirms the hardship reason [GUIDE-LOSSMIT-STEPS]."
    [citation] = answer.citations
    assert (citation["type"], citation["id"]) == ("guide", "GUIDE-LOSSMIT-STEPS")
    assert citation["lines"] == chat.guide()["GUIDE-LOSSMIT-STEPS"]["lines"]
    assert "illustrative" in citation["source"]


async def test_a_process_answer_never_ends_empty_handed(session: AsyncSession) -> None:
    await seed(session, "a-long-password")
    unusable = "Staff may wait 90 days."
    model = GuideReader(unusable, unusable)
    answer = await chat.ask(session, "And mortgages?", "", gateway=model)  # type: ignore[arg-type]

    assert "90" not in answer.text
    assert "[GUIDE-LOSSMIT-STEPS]." in answer.text
    assert [c["id"] for c in answer.citations] == ["GUIDE-LOSSMIT-PURPOSE", "GUIDE-LOSSMIT-STEPS"]


async def test_general_background_is_marked_and_keeps_no_remembered_figure(
    session: AsyncSession,
) -> None:
    await seed(session, "a-long-password")
    said = "In general: forbearance pauses payments. It usually lasts 6 months."
    model = Unaided(said, said)
    answer = await chat.ask(session, "What is forbearance?", "", gateway=model)  # type: ignore[arg-type]
    assert answer.text == f"In general: forbearance pauses payments.\n\n{chat.UNCHECKED}"

    # Beside a look-up, the marker alone brings the note.
    mixed = "In general: forbearance is a pause in payments."
    answer = await chat.ask(session, "And?", "", gateway=GuideReader(mixed))  # type: ignore[arg-type]
    assert answer.text.endswith(chat.UNCHECKED)
    # An answer from the records carries none.
    counted = Scripted("There are cases to look at.")
    answer = await chat.ask(session, "How many?", "", gateway=counted)  # type: ignore[arg-type]
    assert chat.UNCHECKED not in answer.text


async def test_cards_come_with_the_answer_and_come_back_with_the_conversation(
    client: httpx.AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(session, "a-long-password")
    await session.commit()
    listed, failed = await chat._run_tool(session, ToolCall("1", "list_cases", {}))
    assert not failed and listed["total"] >= 1

    async def scripted(*_: Any, **__: Any) -> chat.Answer:
        return chat.Answer("Here are the cases.", calls=[("list_cases", {}, listed)])

    monkeypatch.setattr(chat, "ask", scripted)
    mine = _headers("admin")
    reply = await client.post(f"{URL}/messages", headers=mine, json={"question": "List them"})
    assert reply.status_code == 200, reply.text
    [card] = reply.json()["answer"]["surfaces"]
    assert card["version"] == "1.0"
    assert card["createSurface"]["metadata"] == {"kind": "list"}
    rows = card["createSurface"]["dataModel"]["cases"]
    assert len(rows) == listed["shown"]
    assert all(row["case"].get("caseId") for row in rows)  # each case links to its own page

    conversation = reply.json()["conversation_id"]
    kept = await client.get(f"{URL}/conversations/{conversation}", headers=mine)
    question, answer = kept.json()["messages"]
    assert question["surfaces"] == []
    assert answer["surfaces"] == [card]  # rebuilt from the stored look-up, the same card


def test_the_pipeline_arrows_leave_out_the_ones_another_path_implies() -> None:
    arrows = {(a["from"], a["to"]) for a in chat._links()}
    assert arrows == {
        ("intake", "documents"),
        ("documents", "hardship_reading"),
        ("hardship_reading", "budget"),
        ("hardship_reading", "confirmation"),
        ("budget", "rules"),
        ("confirmation", "rules"),
        ("rules", "research"),
        ("research", "report"),
    }


async def test_the_pipeline_and_the_history_of_a_case_can_be_looked_up(
    session: AsyncSession,
) -> None:
    await seed(session, "a-long-password")
    ids = await chat.case_ids(session)

    async def look(tool: str, **arguments: Any) -> dict[str, Any]:
        output, failed = await chat._run_tool(session, ToolCall("1", tool, arguments))
        assert not failed
        return output

    piped = await look("case_pipeline", case_ref="LM-0001")
    assert piped["has_pipeline"] is True
    assert [s["stage"] for s in piped["stages"]] == [s.value for s in PipelineStage]
    assert {s["name"] for s in piped["stages"]} >= {"Intake", "Report"}
    assert piped["links"] == chat._links()
    # Only a loss mitigation case has a pipeline; a case that is not there is not found.
    assert (await look("case_pipeline", case_ref="LP-0001"))["has_pipeline"] is False
    assert (await look("case_pipeline", case_ref="XX-1"))["found"] is False

    session.add(
        CaseStatusChange(
            case_id=uuid.UUID(ids["LP-0001"]),
            from_status="submitted",
            to_status="with_our_team",
            reason="Picked up",
            actor_id=None,
        )
    )
    await session.flush()
    history = await look("case_history", case_ref="LP-0001")
    [change] = history["changes"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", change.pop("date"))
    assert change == {
        "from": "Submitted",
        "to": "With our team",
        "reason": "Picked up",
        "by": "the system",
    }
    assert (await look("case_history", case_ref="LM-0001"))["changes"] == []
    assert chat._status_name("open") == "Open"
    assert chat._status_name("something_new") == "Something new"


async def test_a_model_laid_out_card_is_kept_as_it_was_shown(
    client: httpx.AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(session, "a-long-password")
    await session.commit()
    listed, _ = await chat._run_tool(session, ToolCall("1", "list_cases", {}))
    shown = [{"version": "1.0", "createSurface": {"surfaceId": "kept", "components": []}}]
    asked: dict[str, Any] = {}

    async def scripted(*_: Any, **__: Any) -> chat.Answer:
        return chat.Answer("Here are the cases.", calls=[("list_cases", {}, listed)])

    async def laid_out(**given: Any) -> list[dict[str, Any]]:
        asked.update(given)
        return shown

    monkeypatch.setattr(chat, "ask", scripted)
    monkeypatch.setattr(a2ui_compose, "compose", laid_out)
    mine = _headers("admin")
    reply = await client.post(f"{URL}/messages", headers=mine, json={"question": "List them"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["answer"]["surfaces"] == shown
    assert asked["question"] == "List them" and asked["answer"] == "Here are the cases."
    assert asked["ids"]["LP-0001"] and [c[0] for c in asked["calls"]] == ["list_cases"]

    conversation = reply.json()["conversation_id"]
    kept = await client.get(f"{URL}/conversations/{conversation}", headers=mine)
    assert kept.json()["messages"][1]["surfaces"] == shown  # as it was shown, not laid out again

    # A message from before cards were kept has none stored: they are rebuilt from its look-ups.
    await session.execute(sa.update(ChatMessage).values(surfaces=None))
    await session.commit()
    again = await client.get(f"{URL}/conversations/{conversation}", headers=mine)
    [rebuilt] = again.json()["messages"][1]["surfaces"]
    assert rebuilt["createSurface"]["metadata"] == {"kind": "list"}
