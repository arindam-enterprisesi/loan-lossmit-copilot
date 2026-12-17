"""Routing in the chats and the guideline assistant: one choice per question, and a stronger model
when the checks leave nothing to show."""

from types import SimpleNamespace
from typing import Any

import pytest

from app.agents import chat
from app.llm.gateway import StepResult
from app.llm.routing import Choice, routing_choice, routing_enabled
from app.rag import answer as rag_answer
from app.rag.store import build_store


class Turns:
    """A gateway that replies with ``texts`` in order and keeps the tier of each call."""

    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)
        self.tiers: list[Any] = []

    async def step(self, task: str, prompt: str, variables: Any, tools: Any, **kw: Any) -> Any:
        self.tiers.append(kw["tier"])
        return StepResult(self.texts.pop(0), (), task, prompt, "p", "m", 1, 1, 1)


async def cite(session: Any, answer: Any) -> list[dict[str, Any]]:
    return []


def chooser(monkeypatch: pytest.MonkeyPatch, module: Any, tier: str) -> list[str]:
    asked: list[str] = []

    def route(question: str, earlier: str = "") -> Choice:
        asked.append(question)
        return Choice(tier, "chosen", 0.9, 0.1)  # type: ignore[arg-type]

    monkeypatch.setattr(module, "route_question", route)
    return asked


async def chat_ask(gateway: Turns) -> Any:
    return await chat.ask(
        None,  # type: ignore[arg-type]
        "How many cases?",
        "",
        gateway=gateway,  # type: ignore[arg-type]
        tools={},
        cite=cite,
    )


async def test_routing_off_asks_no_decision_model(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = chooser(monkeypatch, chat, "light")
    gateway = Turns("There are none.")
    await chat_ask(gateway)
    assert (asked, gateway.tiers) == ([], [None])


async def test_a_rewrite_runs_on_standard(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = chooser(monkeypatch, chat, "light")
    gateway = Turns("There are 7 cases.", "There are none.")  # 7 was not looked up
    with routing_choice(True):
        await chat_ask(gateway)
    assert asked == ["How many cases?"]
    assert gateway.tiers == ["light", "standard"]


class Answers:
    """A gateway whose guideline answers have no citation the first ``bad`` times."""

    def __init__(self, bad: int) -> None:
        self.bad = bad
        self.tiers: list[Any] = []

    async def run(self, task: str, prompt: str, variables: Any, model: Any, **kw: Any) -> Any:
        self.tiers.append(kw["tier"])
        markers = [] if len(self.tiers) <= self.bad else [1]
        output = model.model_validate(
            {
                "status": "answered",
                "sentences": [{"text": "The guide says so.", "citations": markers, "quote": None}],
                "comparison": None,
                "facts_to_check": [],
            }
        )
        return SimpleNamespace(
            output=output,
            provider="p",
            model=str(kw["tier"]),
            prompt_id=prompt,
            input_tokens=10,
            output_tokens=1,
        )


@pytest.mark.parametrize(
    ("tier", "bad", "tiers", "status"),
    [
        ("light", 0, ["light"], "answered"),
        ("light", 1, ["light", "standard"], "answered"),
        ("light", 2, ["light", "standard"], "no_support"),
        ("standard", 1, ["standard"], "no_support"),
    ],
)
async def test_a_light_answer_with_nothing_left_is_tried_once_more(
    monkeypatch: pytest.MonkeyPatch, tier: str, bad: int, tiers: list[str], status: str
) -> None:
    chooser(monkeypatch, rag_answer, tier)
    gateway = Answers(bad)
    with routing_choice(True):
        answer = await rag_answer.ask(
            "How is overtime income evaluated?",
            store=build_store(),
            gateway=gateway,  # type: ignore[arg-type]
        )
    assert (gateway.tiers, answer.status) == (tiers, status)
    assert answer.model["input_tokens"] == 10 * len(tiers)


def test_a_choice_lasts_only_for_its_block() -> None:
    with routing_choice(True):
        assert routing_enabled() is True
        with routing_choice(None):  # no choice: the server's setting
            assert routing_enabled() is False
    assert routing_enabled() is False
