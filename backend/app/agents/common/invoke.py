"""Build an agent and run it: ``make_agent`` then ``run_agent``.

An agent here is plain ``create_agent`` (docs.langchain.com/oss/python/langchain/agents): a model
from ``app.llm.models``, tools, a system prompt from ``backend/app/prompts``, an optional response
schema and the middleware in ``app.agents.middleware``. This module only wires them together so
every pillar builds agents the same way and reads the run log from the same place.

    agent, user_message = make_agent("whatif_analyst", "whatif-analyst@1", variables, [what_if],
                                     WhatIfNote, max_steps=6, max_calls_per_turn=4)
    result = await run_agent(agent, user_message, ctx)
    result.output      # a WhatIfNote
    result.info        # provider, model, prompt_id, input_tokens, output_tokens for ``agent_runs``
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy, ToolStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel

from app.agents.middleware import AgentModelError, agent_middleware, identify
from app.agents.tools.context import ToolContext, Usage
from app.llm.routing import Tier

# One model turn and its tool turn are two graph steps; the middleware ends a run after
# ``max_steps`` tool turns, one answer turn and at most one reminder and one re-ask, so this is
# only a backstop that is never reached.
STEPS_BACKSTOP = 4


@dataclass(frozen=True)
class AgentResult:
    output: Any  # the validated answer (the response schema), or the last reply's text
    messages: list[AnyMessage]  # the whole conversation: tool calls and their results included
    usage: Usage  # tokens, model calls, tool calls and whether the step budget ran out
    info: dict[str, Any]  # provider, model, prompt_id, input_tokens, output_tokens


def _strategy(schema: Any, model: BaseChatModel) -> Any:
    """A bare schema class becomes an explicit strategy: the provider's own structured output when
    the model has it, else a tool call. Either way a reply that does not validate raises, so the
    middleware can ask once more (the tool strategy's own retry would echo the values)."""
    if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
        return schema
    if (getattr(model, "profile", None) or {}).get("structured_output"):
        return ProviderStrategy(schema)
    return ToolStrategy(schema, handle_errors=False)


def make_agent(
    task: str,
    prompt_id: str,
    variables: dict[str, Any],
    tools: Sequence[Any],
    response_format: Any = None,
    *,
    model: BaseChatModel | None = None,
    tier: Tier | None = None,
    max_steps: int,
    max_calls_per_turn: int,
    require_tool: str | None = None,
    reminder: str = "",
) -> tuple[Any, str]:
    """``(agent, user_message)``: the agent is ``create_agent`` with the task's model, the prompt's
    system text and the middleware; the user message is the prompt's user text, for ``run_agent``.

    ``task`` picks the model in ``config/llm.yaml``, and ``tier`` the one ``config/routing.yaml``
    names instead. ``model`` replaces it (tests pass a scripted
    one). ``response_format`` is a Pydantic class, or a ``ProviderStrategy``/``ToolStrategy``.
    """
    from app.llm.models import describe_model, get_model, render_prompt

    system, user = render_prompt(prompt_id, variables)
    if model is None:
        model = get_model(task, tier=tier)
        provider, model_id = describe_model(task, tier=tier)
    else:
        provider, model_id = identify(model)
    graph = create_agent(
        model,
        list(tools),
        system_prompt=system,
        response_format=_strategy(response_format, model) if response_format is not None else None,
        middleware=agent_middleware(
            max_steps=max_steps,
            max_calls_per_turn=max_calls_per_turn,
            require_tool=require_tool,
            reminder=reminder,
            task=task,
            prompt_id=prompt_id,
            provider=provider,
            model=model_id,
        ),
        context_schema=ToolContext,
        name=task,
    )
    return graph.with_config(recursion_limit=(max_steps + STEPS_BACKSTOP) * 2 + 5), user


async def run_agent(
    agent: Any,
    user_message: str,
    ctx: ToolContext,
    *,
    thread_config: RunnableConfig | None = None,
) -> AgentResult:
    """Run the agent to its answer. A model that fails raises ``AgentModelError``; a tool that
    fails never stops the run; a spent step budget ends it cleanly (``usage.exhausted``)."""
    state = await agent.ainvoke(
        {"messages": [HumanMessage(user_message)]}, config=thread_config, context=ctx
    )
    messages: list[AnyMessage] = list(state["messages"])
    if "structured_response" in state:  # the agent has a response schema
        output = state["structured_response"]
        if output is None:
            raise AgentModelError(
                str(getattr(agent, "name", None) or "agent"),
                "the model gave no answer in the required format",
                ctx.prompt_id,
            )
    else:
        output = messages[-1].text if messages else ""
    usage = ctx.usage
    info = {
        "provider": usage.provider,
        "model": usage.model,
        "prompt_id": ctx.prompt_id,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
    }
    return AgentResult(output=output, messages=messages, usage=usage, info=info)
