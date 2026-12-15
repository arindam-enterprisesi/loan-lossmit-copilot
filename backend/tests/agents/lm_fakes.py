"""A fake model for the loss mitigation agents: one object that answers every agent of the run.

``LmFake`` is what ``model_override`` hands out (``fake.factory``): each task (supervisor, the
three sub-agents, the Writer and the Critic) gets a chat model that replies from what it was given.
What it cites is read out of the tool results it was shown, so it cites what a tool really
returned. It can be told to find nothing for an item, to fail one agent, or to draft wording the
checks must remove.
Every call is recorded (``requests``), with all the text the model was sent.

``classic`` is the same for the guideline assistant the classic Researcher asks through the gateway.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ConfigDict, Field

from app.llm.types import AdapterRequest, AdapterResponse

ASK = {
    "option:repayment_plan": "What are the conditions of a repayment plan?",
    "option:forbearance": "When is forbearance considered?",
    "option:payment_deferral": "What are the conditions of a payment deferral?",
    "option:loan_modification": "What are the conditions of a loan modification?",
    "topic:missing_document": "The application is missing a document. What must the servicer do?",
    "topic:evaluation_time": "How long does a servicer have to evaluate a complete application?",
}
SCENARIO_TEXT = "Hypothetical: with another documented income the target payment differs."


def block(tag: str, text: str) -> str:
    found = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", text, re.S)
    return found[1] if found else ""


@dataclass
class Request:
    """One model call: who asked, and everything the model was sent."""

    task: str
    sent: str
    tools: list[str] = field(default_factory=list)
    output_model: str = ""  # for a gateway call: the schema asked for


class _Chat(BaseChatModel):
    """The chat model one task gets. It holds no script: ``fake`` decides every reply."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    fake: Any
    task: str
    bound: list[str] = Field(default_factory=list)
    provider: str = "fake"
    model_name: str = "fake-1"
    profile: Any = Field(default_factory=lambda: {"structured_output": True, "tool_calling": True})

    @property
    def _llm_type(self) -> str:
        return "lm-fake"

    def _get_ls_params(self, stop: list[str] | None = None, **kwargs: Any) -> Any:
        return {"ls_provider": self.provider, "ls_model_name": self.model_name}

    def bind_tools(self, tools: Sequence[Any], *, tool_choice: Any = None, **kwargs: Any) -> Any:
        names = [getattr(t, "name", None) or t.get("name") or t["function"]["name"] for t in tools]
        return self.model_copy(update={"bound": names})

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError("the agents are async")

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        message = await self.fake.reply(self.task, messages, self.bound)
        return ChatResult(generations=[ChatGeneration(message=message)])


def _text(messages: Sequence[BaseMessage]) -> str:
    return " ".join(" ".join(str(m.content) for m in messages).split())


def _calls(*pairs: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"name": n, "args": a, "id": f"c{uuid.uuid4().hex[:8]}", "type": "tool_call"}
        for n, a in pairs
    ]


def _turn(
    text: str = "", calls: list[dict[str, Any]] | None = None, tokens: tuple[int, int] = (7, 2)
) -> AIMessage:
    return AIMessage(
        content=text,
        tool_calls=calls or [],
        usage_metadata={
            "input_tokens": tokens[0],
            "output_tokens": tokens[1],
            "total_tokens": sum(tokens),
        },
    )


class LmFake:
    """Answers every agent of the loss mitigation run; records every request."""

    name = "fake"

    def __init__(
        self,
        *,
        drafts: list[dict[str, Any]],
        fail: set[str] | None = None,
        nothing_for: set[str] | None = None,
        scenario_text: str = SCENARIO_TEXT,
        supervise: bool = True,
        search: bool = True,
        critic: str = "pass",
    ) -> None:
        self.writer_drafts = drafts
        self.fail = fail or set()  # "guideline" or "regulation": that researcher's model is down
        self.nothing_for = nothing_for or set()  # items whose researcher cites no passage
        self.scenario_text = scenario_text
        self.supervise = supervise  # False: the Supervisor calls no tool, so the fixed tasks run
        self.search = search  # False: the researchers answer without looking anything up
        self.critic = critic
        self.requests: list[Request] = []
        self.on_writer: Callable[[], Awaitable[None]] | None = (
            None  # runs once, as the Writer is asked
        )

    # --- the seams --------------------------------------------------------------------------

    def factory(self, task: str, provider: str | None = None) -> BaseChatModel:
        return _Chat(fake=self, task=task)

    def asked(self, task: str) -> list[Request]:
        return [r for r in self.requests if r.task == task]

    async def reply(self, task: str, messages: list[BaseMessage], tools: list[str]) -> AIMessage:
        self.requests.append(Request(task, _text(messages), tools))
        user = next((str(m.content) for m in messages if isinstance(m, HumanMessage)), "")
        shown = [m for m in messages if isinstance(m, ToolMessage)]
        if task == "supervisor":
            return self.supervisor(user, shown)
        if task in ("guideline_researcher", "regulation_researcher"):
            return self.researcher(task, user, shown)
        if task == "whatif_analyst":
            return self.analyst(shown)
        if task == "critic":
            return self.critique(tools, shown)
        if task == "lm_writer":
            return await self.writer()
        raise AssertionError(task)

    # --- what each agent does ---------------------------------------------------------------

    def plan(self, items: list[str], gaps: list[str]) -> list[tuple[str, dict[str, Any]]]:
        """The Supervisor's calls: the first round over every item, or the follow-up for gaps."""
        calls: list[tuple[str, dict[str, Any]]] = []
        for item in gaps or items:
            tool = (
                "ask_guide_researcher"
                if item.startswith("option:")
                else ("ask_regulation_researcher")
            )
            ask = ("Asked another way: " if gaps else "") + ASK[item]
            calls.append((tool, {"items": [item], "ask": ask}))
        if not gaps:
            calls.append(
                (
                    "ask_whatif_analyst",
                    {
                        "items": ["option:loan_modification"],
                        "ask": "Try a documented income of 5000.00",
                        "change": "budget",
                    },
                )
            )
        return calls

    def supervisor(self, user: str, shown: list[ToolMessage]) -> AIMessage:
        if not self.supervise:
            return _turn("Done.")
        items = re.findall(r"^- ((?:option|topic):\w+) \|", block("items", user), re.M)
        if not shown:
            return _turn(calls=_calls(*self.plan(items, [])))
        coverage = [m for m in shown if m.name == "coverage"]
        if not coverage:
            return _turn(calls=_calls(("coverage", {})))
        line = next(ln for ln in coverage[0].text.splitlines() if "no supporting passage" in ln)
        gaps = re.findall(r"(?:option|topic):\w+", line)
        first_round = len(self.plan(items, []))
        followed = len([m for m in shown if m.name != "coverage"]) > first_round
        if gaps and not followed:
            return _turn(calls=_calls(*self.plan(items, gaps)))
        return _turn("Done.")

    def researcher(self, task: str, user: str, shown: list[ToolMessage]) -> AIMessage:
        regulation = task == "regulation_researcher"
        if not shown and self.search:
            kind = "regulation" if regulation else "guideline"
            if kind in self.fail:
                raise RuntimeError(f"{kind} is down")
            source = "regulation_x" if regulation else "guidelines"
            calls = [("search_passages", {"query": block("question", user), "source_set": source})]
            if regulation:
                calls.append(("get_case_facts", {}))
            return _turn(calls=_calls(*calls))
        return _turn(json.dumps(self.note(user, " ".join(m.text for m in shown))))

    def note(self, user: str, tool_text: str) -> dict[str, Any]:
        items = set(re.findall(r"(?:option|topic):\w+", block("items", user)))
        found = re.findall(r"\[([\w\-]+\.[\w.\-]+)\]", tool_text)
        ids = [] if items & self.nothing_for else found[:1]
        return {
            "references": [
                {"passage_id": i, "summary": "The passage covers this point.", "quote": None}
                for i in ids
            ],
            "facts_to_check": [],
            "gaps": [] if ids else ["Nothing in the passages searched covers this"],
        }

    def analyst(self, shown: list[ToolMessage]) -> AIMessage:
        if not shown and self.search:
            return _turn(calls=_calls(("rules_what_if", {"gross_monthly_income": "5000.00"})))
        refs = re.findall(r"(what_if\.\d+\.target_payment)\b", " ".join(m.text for m in shown))
        body = {
            "scenarios": [
                {
                    "label": "another documented income",
                    "figure_refs": refs[:1],
                    "explanation": self.scenario_text,
                }
            ]
            if refs
            else []
        }
        return _turn(json.dumps(body))

    def critique(self, tools: list[str], shown: list[ToolMessage]) -> AIMessage:
        if tools and "check_option_claims" in tools and not shown and self.search:
            return _turn(
                calls=_calls(
                    ("check_option_claims", {"text": "All conditions are met."}),
                    ("get_hardship_profile", {}),
                )
            )
        return _turn(json.dumps({"verdict": self.critic, "fixes": []}))

    async def writer(self) -> AIMessage:
        if self.on_writer is not None:
            hook, self.on_writer = self.on_writer, None
            await hook()
        drafts = self.writer_drafts
        body = drafts.pop(0) if len(drafts) > 1 else drafts[0]
        return _turn(json.dumps(body), tokens=(11, 5))

    # --- the classic Researcher: the guideline assistant, through the gateway ----------------

    @property
    def classic(self) -> _Classic:
        return _Classic(self)


class _Classic:
    """A gateway adapter: answers the guideline assistant's question with one cited sentence."""

    name = "fake"

    def __init__(self, fake: LmFake) -> None:
        self.fake = fake

    async def complete(self, request: AdapterRequest) -> AdapterResponse:
        asked = request.output_model.__name__ if request.output_model else ""
        sent = " ".join(" ".join(m.content or "" for m in request.messages).split())
        self.fake.requests.append(Request("gateway", sent, output_model=asked))
        assert asked == "GuidelineAnswerResult", asked
        body = {
            "status": "answered",
            "sentences": [
                {"text": "The passage covers this point.", "citations": [1], "quote": None}
            ],
            "comparison": None,
            "facts_to_check": ["The date the application was received"],
        }
        return AdapterResponse(text=json.dumps(body), input_tokens=10, output_tokens=10)
