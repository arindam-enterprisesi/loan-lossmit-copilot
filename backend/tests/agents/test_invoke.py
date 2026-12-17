"""``make_agent`` and ``run_agent`` (``app.agents.common.invoke``) on a scripted model.

``app.llm.models`` (model and prompt lookup) is stood in for by a small fake module, so these tests
need neither a provider nor the prompt files."""

import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from langchain.agents.structured_output import ProviderStrategy, ToolStrategy
from langchain.tools import ToolRuntime, tool
from langchain_core.messages import SystemMessage, ToolMessage
from pydantic import BaseModel

from app.agents.common.invoke import AgentResult, _strategy, make_agent, run_agent
from app.agents.middleware import AgentModelError
from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolOutput
from tests.agents.fakes import Said, ScriptedChatModel, call, make_context, reply, script

ANSWER = '{"answer": "done"}'


class WordArgs(BaseModel):
    word: str


@tool("count_characters", args_schema=WordArgs, response_format="content_and_artifact")
async def count_characters(word: str, runtime: ToolRuntime[ToolContext]) -> tuple[str, ToolOutput]:
    """Count the characters in a word."""
    return f"{word} has {len(word)} characters", ToolOutput(summary="counted")


@pytest.fixture
def fake_models(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A stand-in for ``app.llm.models`` that records what it was asked for."""
    seen = SimpleNamespace(rendered=[], models=[], described=[], tiers=[], model=script())
    module = ModuleType("app.llm.models")

    def render_prompt(prompt_id: str, variables: dict[str, Any]) -> tuple[str, str]:
        seen.rendered.append((prompt_id, variables))
        return f"SYSTEM for {prompt_id}", f"USER {variables['task']}"

    def get_model(
        task: str, provider: str | None = None, *, tier: str | None = None
    ) -> ScriptedChatModel:
        seen.models.append((task, provider))
        seen.tiers.append(tier)
        return seen.model  # type: ignore[no-any-return]

    def describe_model(
        task: str, provider: str | None = None, *, tier: str | None = None
    ) -> tuple[str, str]:
        seen.described.append(task)
        seen.tiers.append(tier)
        return "bedrock", "claude-test"

    module.render_prompt = render_prompt  # type: ignore[attr-defined]
    module.get_model = get_model  # type: ignore[attr-defined]
    module.describe_model = describe_model  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.llm.models", module)
    return seen


def build(model: ScriptedChatModel | None = None, **kwargs: Any) -> tuple[Any, str]:
    kwargs.setdefault("max_steps", 4)
    kwargs.setdefault("max_calls_per_turn", 3)
    return make_agent(
        "whatif_analyst",
        "whatif-analyst@1",
        {"task": "try it"},
        [count_characters],
        kwargs.pop("response_format", Said),
        model=model,
        **kwargs,
    )


async def test_make_agent_renders_the_prompt_and_builds_the_agent(
    fake_models: SimpleNamespace,
) -> None:
    model = script(reply(text=ANSWER))
    agent, user = build(model)
    assert user == "USER try it"
    assert fake_models.rendered == [("whatif-analyst@1", {"task": "try it"})]
    result = await run_agent(agent, user, make_context())
    first_call = model.calls_seen[0]
    assert (
        isinstance(first_call[0], SystemMessage)
        and first_call[0].text == "SYSTEM for whatif-analyst@1"
    )
    assert first_call[1].text == "USER try it"
    assert model.names_bound == [["count_characters"]]
    assert isinstance(result, AgentResult)
    assert result.output == Said(answer="done")


async def test_without_a_model_the_task_picks_one(fake_models: SimpleNamespace) -> None:
    fake_models.model = script(reply(text=ANSWER))
    agent, user = build()
    result = await run_agent(agent, user, make_context())
    assert fake_models.models == [("whatif_analyst", None)]
    assert fake_models.described == ["whatif_analyst"]
    assert (result.info["provider"], result.info["model"]) == ("bedrock", "claude-test")


async def test_run_agent_returns_what_the_run_log_needs(fake_models: SimpleNamespace) -> None:
    model = script(
        reply(calls=[call("count_characters", {"word": "abc"})], input_tokens=10, output_tokens=2),
        reply(text=ANSWER, input_tokens=25, output_tokens=7),
    )
    agent, user = build(model)
    ctx = make_context()
    result = await run_agent(agent, user, ctx)
    assert result.info == {
        "provider": "scripted",
        "model": "scripted-1",
        "prompt_id": "whatif-analyst@1",
        "input_tokens": 35,
        "output_tokens": 9,
    }
    assert result.usage is ctx.usage
    assert (result.usage.model_calls, result.usage.tool_calls) == (2, 1)
    tool_results = [m for m in result.messages if isinstance(m, ToolMessage)]
    assert [m.text for m in tool_results] == ["abc has 3 characters"]
    assert tool_results[0].artifact.summary == "counted"


async def test_a_spent_step_budget_still_gives_an_answer(fake_models: SimpleNamespace) -> None:
    model = script(
        reply(calls=[call("count_characters", {"word": "a"})]),
        reply(calls=[call("count_characters", {"word": "bb"})]),
        reply(text=ANSWER),
    )
    agent, user = build(model, max_steps=2)
    result = await run_agent(agent, user, make_context())
    assert result.usage.exhausted is True
    assert result.output == Said(answer="done")


async def test_an_answer_that_does_not_validate_is_asked_again(
    fake_models: SimpleNamespace,
) -> None:
    model = script(reply(text='{"nope": 1}'), reply(text=ANSWER))
    agent, user = build(model)
    result = await run_agent(agent, user, make_context())
    assert result.output == Said(answer="done")
    assert result.usage.model_calls == 2


async def test_two_bad_answers_raise_a_safe_error(fake_models: SimpleNamespace) -> None:
    model = script(reply(text="nope"), reply(text="still nope"))
    agent, user = build(model)
    with pytest.raises(AgentModelError, match="after 2 attempts"):
        await run_agent(agent, user, make_context())


async def test_a_failing_model_raises_a_safe_error(fake_models: SimpleNamespace) -> None:
    model = script(TimeoutError("the request for SECRET-TEXT timed out"))
    agent, user = build(model)
    with pytest.raises(AgentModelError) as caught:
        await run_agent(agent, user, make_context())
    assert "SECRET-TEXT" not in str(caught.value)
    assert caught.value.reason == "provider call failed: TimeoutError"
    assert caught.value.task == "whatif_analyst"


async def test_without_a_response_schema_the_output_is_the_reply_text(
    fake_models: SimpleNamespace,
) -> None:
    model = script(reply(text="a plain answer"))
    agent, user = build(model, response_format=None)
    result = await run_agent(agent, user, make_context())
    assert result.output == "a plain answer"


async def test_require_tool_reaches_the_middleware(fake_models: SimpleNamespace) -> None:
    model = script(
        reply(text=ANSWER),  # answers without having run the tool
        reply(calls=[call("count_characters", {"word": "abc"})]),
        reply(text=ANSWER),
    )
    agent, user = build(
        model, require_tool="count_characters", reminder="Run count_characters now."
    )
    result = await run_agent(agent, user, make_context())
    assert result.usage.model_calls == 3 and result.usage.tool_calls == 1
    assert any(m.text == "Run count_characters now." for m in model.calls_seen[1])


def test_the_recursion_limit_is_a_backstop_above_the_budget(fake_models: SimpleNamespace) -> None:
    agent, _ = build(script(), max_steps=6)
    assert agent.config["recursion_limit"] > 2 * (6 + 1)


def test_a_bare_schema_becomes_an_explicit_strategy() -> None:
    assert isinstance(_strategy(Said, script()), ProviderStrategy)
    plain = ScriptedChatModel(profile={"structured_output": False})
    strategy = _strategy(Said, plain)
    assert isinstance(strategy, ToolStrategy) and strategy.handle_errors is False
    explicit = ProviderStrategy(Said)
    assert _strategy(explicit, script()) is explicit


def test_a_tier_reaches_the_model_and_the_run_log(fake_models: SimpleNamespace) -> None:
    make_agent(
        "echo",
        "echo@1",
        {"task": "x"},
        [],
        tier="standard",
        max_steps=1,
        max_calls_per_turn=1,
    )
    assert fake_models.tiers == ["standard", "standard"]
