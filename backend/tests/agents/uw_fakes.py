"""A scripted team for the underwriting copilot: one fake that answers every agent of a run.

The agents of a run share one fake, side by side, so a fixed list of turns cannot work. This one
answers by the task it was built for (``model_factory`` gets the task) and by what the conversation
already holds, so it needs no order. It reads the passage IDs and the figures the tools returned out
of the tool messages, so what it cites is what a tool really gave it, and it can be told to cite
something it was not given, to fail, or to answer slowly.

    team = Team(plans={1: PLAN})
    with model_override(team.factory):
        report = await run_underwriting(session, case_id)
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from tests.agents.fakes import ScriptedChatModel, call, reply

F1_ASK = "How are deposit accounts and gift funds verified for the funds to close?"
F2_ASK = "What happens if a statement page is missing?"
WHAT_IF_ASK = "What if the funds to close were lower?"
NOTHING_ASK = "zzqx wvut plorp"
PLAN = [
    {"findings": ["F1"], "agent": "guideline_researcher", "ask": F1_ASK},
    {"findings": ["F1"], "agent": "whatif_analyst", "ask": WHAT_IF_ASK},
    {"findings": ["F2"], "agent": "guideline_researcher", "ask": F2_ASK},
]
TOOL_OF = {
    "guideline_researcher": "ask_guideline_researcher",
    "whatif_analyst": "ask_whatif_analyst",
}


class TeamModel(ScriptedChatModel):
    """One agent's model: it asks its team (``brain``) what to say."""

    brain: Any = None
    task: str = ""

    def _next(self, messages: list[BaseMessage]) -> AIMessage:
        self.calls_seen.append(list(messages))
        return self.brain.answer(self.task, messages)  # type: ignore[no-any-return]

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        async with self.brain.busy():
            return ChatResult(generations=[ChatGeneration(message=self._next(messages))])


class _Busy:
    def __init__(self, team: Team) -> None:
        self.team = team

    async def __aenter__(self) -> None:
        self.team.in_flight += 1
        self.team.most_in_flight = max(self.team.most_in_flight, self.team.in_flight)
        if self.team.delay:
            await asyncio.sleep(self.team.delay)

    async def __aexit__(self, *exc: object) -> None:
        self.team.in_flight -= 1


class Team:
    """Answers every call of the agentic copilot and records how often each task was asked."""

    def __init__(
        self,
        *,
        plans: dict[int, list[dict[str, Any]]] | None = None,
        drafts: list[dict[str, Any]] | None = None,
        critic: str = "pass",
        fail: set[str] | None = None,
        delay: float = 0.0,
        cite: list[str] | None = None,
        scenario_text: str = "The DTI would be 44.11%.",
        good_draft: dict[str, Any] | None = None,
        critic_tools: bool = True,
    ) -> None:
        self.plans = {1: PLAN} if plans is None else plans
        self.drafts = list(drafts or [good_draft or {}])
        self.critic = critic
        self.fail = fail or set()
        self.delay = delay
        self.critic_tools = critic_tools  # False: the classic Critic, which has no tools
        self.cite = cite  # passage IDs to cite instead of the one a tool returned
        self.scenario_text = scenario_text
        self.asked: dict[str, int] = {}  # model calls by task
        self.models: list[TeamModel] = []
        self.in_flight = 0
        self.most_in_flight = 0

    # --- the seam ------------------------------------------------------------------------------

    def factory(self, task: str, provider: str | None = None) -> TeamModel:
        model = TeamModel(brain=self, task=task)
        self.models.append(model)
        return model

    def busy(self) -> _Busy:
        return _Busy(self)

    def count(self, task: str) -> int:
        return self.asked.get(task, 0)

    def broke(self, kind: str) -> None:
        if kind in self.fail:
            raise RuntimeError(f"{kind} is down")

    # --- the answers ---------------------------------------------------------------------------

    def answer(self, task: str, messages: list[BaseMessage]) -> AIMessage:
        self.asked[task] = self.asked.get(task, 0) + 1
        if task == "supervisor":
            return self.supervisor(messages)
        if task == "guideline_researcher":
            return self.guideline(messages)
        if task == "whatif_analyst":
            return self.whatif(messages)
        if task == "critic":
            return self.reviewer(messages)
        if task == "underwriting_writer":
            self.broke("writer")
            draft = self.drafts.pop(0) if len(self.drafts) > 1 else self.drafts[0]
            return reply(json.dumps(draft), input_tokens=11, output_tokens=5)
        raise AssertionError(task)

    def supervisor(self, messages: list[BaseMessage]) -> AIMessage:
        turns = [m for m in messages if isinstance(m, AIMessage)]
        tools = [m for m in messages if isinstance(m, ToolMessage)]
        if "Tool results so far" in "".join(m.text for m in messages[1:] if m.type == "human"):
            return reply("Done.", input_tokens=7, output_tokens=2)  # the budget is spent
        if not turns:
            self.broke("supervisor")
            return self.hand_out(1)
        if not any(c["name"] == "coverage" for t in turns for c in t.tool_calls):
            return reply(calls=[call("coverage")], input_tokens=7, output_tokens=2)
        rounds = sum(1 for t in turns if any(c["name"] in TOOL_OF.values() for c in t.tool_calls))
        if rounds < 2 and "Without a supporting passage" in tools[-1].text:
            return self.hand_out(rounds + 1)
        return reply("Done.", input_tokens=7, output_tokens=2)

    def hand_out(self, round_no: int) -> AIMessage:
        tasks = self.plans.get(round_no, [])
        if not tasks:
            return reply("Nothing to research.", input_tokens=7, output_tokens=2)
        calls = [
            call(TOOL_OF[t["agent"]], {"findings": t["findings"], "ask": t["ask"]}) for t in tasks
        ]
        return reply(calls=calls, input_tokens=7, output_tokens=2)

    def guideline(self, messages: list[BaseMessage]) -> AIMessage:
        tools = [m for m in messages if isinstance(m, ToolMessage)]
        if not tools:
            self.broke("guideline")
            question = re.search(r"<question>\n(.*?)\n</question>", first_user(messages), re.S)
            assert question is not None
            return reply(
                calls=[call("search_passages", {"query": question[1]})],
                input_tokens=7,
                output_tokens=2,
            )
        found = re.findall(r"\[([\w\-]+\.[\w.\-]+)\]", "\n".join(m.text for m in tools))
        ids = self.cite if self.cite is not None else found[:1]
        refs = [
            {"passage_id": i, "summary": "The passage covers this point.", "quote": None}
            for i in ids
        ]
        note = {
            "references": refs,
            "facts_to_check": ["The date the statement was received"] if refs else [],
            "gaps": [] if refs else ["Nothing in the guidelines searched covers this"],
        }
        return reply(json.dumps(note), input_tokens=11, output_tokens=5)

    def whatif(self, messages: list[BaseMessage]) -> AIMessage:
        tools = [m for m in messages if isinstance(m, ToolMessage)]
        if not tools:
            self.broke("whatif")
            return reply(
                calls=[call("what_if", {"loan_amount": "320000.00"})],
                input_tokens=7,
                output_tokens=2,
            )
        refs = re.findall(r"(what_if\.\d+\.dti)", "\n".join(m.text for m in tools))
        note = {
            "scenarios": [
                {
                    "label": "with lower funds to close",
                    "figure_refs": refs[:1],
                    "explanation": self.scenario_text,
                }
            ]
        }
        return reply(json.dumps(note), input_tokens=11, output_tokens=5)

    def reviewer(self, messages: list[BaseMessage]) -> AIMessage:
        if self.critic_tools and not any(isinstance(m, ToolMessage) for m in messages):
            self.broke("critic_tools")
            return reply(
                calls=[
                    call("lookup_evidence", {"ref": "assets.dti"}),
                    call("check_wording", {"text": "Documented assets are short."}),
                ],
                input_tokens=7,
                output_tokens=2,
            )
        verdict = {"verdict": self.critic, "fixes": []}
        return reply(json.dumps(verdict), input_tokens=11, output_tokens=5)


def first_user(messages: list[BaseMessage]) -> str:
    return next(m.text for m in messages if isinstance(m, HumanMessage))
