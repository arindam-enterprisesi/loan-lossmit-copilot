"""The guideline researcher: a sub-agent that searches the guidelines and reports what the passages
it read say. The Supervisor calls it as a tool, ``ask_guideline_researcher``.

    system prompt   guideline-researcher@2
    tools           search_passages, get_passage
    answer          GuidelineResearchNote, which code checks before anything reaches the report
                    (``validate_guideline_note``): a passage no tool returned cannot be cited

Docs: docs.langchain.com/oss/python/langchain/multi-agent/subagents.
"""

from __future__ import annotations

from typing import Any

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field

from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.research import validate_guideline_note
from app.agents.common.state import AgentResult
from app.agents.tools import get_passage, search_passages
from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolOutput
from app.agents.underwriting.case import findings_of, slices
from app.agents.underwriting.subagent import check_task, counts, run_task
from app.db.enums import AgentRunName
from app.prompts.schemas.research import GuidelineResearchNote

AGENT = AgentRunName.GUIDELINE_RESEARCHER
PROMPT_ID = "guideline-researcher@2"


async def guideline_work(ctx: ToolContext, task: dict[str, Any]) -> AgentResult:
    """Search the guidelines with tools, then report what the passages read say. ``ctx`` is this
    sub-agent's own context (``sub_context``)."""
    assert ctx.dossier is not None
    findings = findings_of(ctx.dossier, ctx.config)
    agent, user = make_agent(
        AGENT.value,
        PROMPT_ID,
        {
            "task": task["ask"],
            "finding": slices(ctx.dossier, findings, task["findings"], ctx.config),
        },
        [search_passages, get_passage],
        GuidelineResearchNote,
        tier=ctx.tier,
        max_steps=ctx.config.tools.steps_for(AGENT.value),
        max_calls_per_turn=ctx.config.tools.max_calls_per_step,
    )
    result = await run_agent(agent, user, ctx)
    checked, removed = validate_guideline_note(
        result.output, retrieved=ctx.retrieved, store=ctx.store
    )
    output = {"scope": task["findings"], "ask": task["ask"], **checked, "removed": removed}
    return {**output, **counts(ctx)}, result.info


class AskGuidelineResearcher(BaseModel):
    findings: list[str] = Field(
        description='IDs of the findings this is for, for example ["F1", "F3"].'
    )
    ask: str = Field(
        description="One short question or topic about a rule, ; not a figure from the case."
    )


@tool(
    "ask_guideline_researcher",
    args_schema=AskGuidelineResearcher,
    response_format="content_and_artifact",
    extras={"audit": lambda args: {"findings": args.get("findings", [])}},
)
async def ask_guideline_researcher(
    findings: list[str], ask: str, runtime: ToolRuntime[ToolContext]
) -> tuple[str, ToolOutput]:
    """
    Ask the guideline researcher what the guidelines say about a topic, for some findings.

    It searches the guideline index and reports the passages that apply, each cited by ID, plus
    what the case file should show and what the guidelines searched do not cover. Give it a topic
    or a question about a rule, never a figure from the case. Call it once per topic, for every
    finding that needs a guideline to be understood. It answers with an error if a finding ID is
    unknown, if the task repeats an earlier one or if the limit of tasks is reached.
    """
    ctx = runtime.context
    task = check_task(ctx, AGENT, findings, ask)
    result = await run_task(ctx, AGENT, task, guideline_work)
    label = ", ".join(task["findings"])
    if not result["ok"]:
        return f"The guideline researcher could not finish the task for {label}.", ToolOutput()
    output = result["output"]
    cited = [r["passage_id"] for r in output["references"]]
    text = (
        f"Guideline researcher for {label}: {len(cited)} passages cited"
        + (f" ({', '.join(cited)})" if cited else "")
        + f", {len(output['gaps'])} gaps noted."
    )
    return text, ToolOutput(data={"task": task}, summary=text, evidence_refs=tuple(cited))
