"""``config/agents.yaml``: review priorities and blocked words for the agents (rule 4)."""

from __future__ import annotations

from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.enums import AgentRunName, AnalysisFeature, ReviewPriority

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "agents.yaml"


class PriorityRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str
    priority: ReviewPriority


class ResearchQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str
    question: str


class ToolBudgets(BaseModel):
    """How much an agent may do with tools, and how much of a tool's answer it is shown."""

    model_config = ConfigDict(extra="forbid")

    max_steps: int = Field(ge=1, le=12)  # model turns before a tool agent must answer
    max_steps_by_agent: dict[str, int] = Field(default_factory=dict)  # per agent, over the default
    max_calls_per_step: int = Field(ge=1, le=8)  # tool calls run from one model turn
    max_result_chars: int = Field(ge=1)  # one tool result, as the model reads it
    max_passage_chars: int = Field(ge=1)  # one passage's text in a search result

    @field_validator("max_steps_by_agent")
    @classmethod
    def _known_agents_and_sane_steps(cls, value: dict[str, int]) -> dict[str, int]:
        known = {a.value for a in AgentRunName}
        for agent, steps in value.items():
            if agent not in known:
                raise ValueError(f"{agent!r} is not an agent ({', '.join(sorted(known))})")
            if not 1 <= steps <= 12:
                raise ValueError(f"{agent}: steps must be between 1 and 12")
        return value

    def steps_for(self, agent: str) -> int:
        return self.max_steps_by_agent.get(agent, self.max_steps)


class ContextBudgets(BaseModel):
    """How much of each kind of text goes into a prompt (see ``app.agents.common.context``)."""

    model_config = ConfigDict(extra="forbid")

    max_block_chars: int = Field(ge=1)  # one block: the dossier, the findings, the guidance
    max_notes_chars: int = Field(ge=1)  # the working notes carried between steps
    max_transcript_chars: int = Field(ge=1)  # tool results shown to the final structured call


class GraphSettings(BaseModel):
    """How the agent graph runs (the pillar's ``graph.py``)."""

    model_config = ConfigDict(extra="forbid")

    # The underwriting copilot plans its research with a Supervisor and runs sub-agents with tools.
    # Off, it asks the fixed questions of ``research_questions`` like the loss mitigation agents.
    agentic_underwriting: bool
    research_rounds: int = Field(ge=1, le=3)  # the Supervisor's plan, then at most this many in all
    max_research_tasks: int = Field(ge=1, le=12)  # sub-agent tasks in one round
    research_concurrency: int = Field(ge=1, le=8)  # sub-agents running at once
    # The same for the loss mitigation recommendation. Off, its Researcher asks about the reached
    # options' rule passages and the configured Regulation X topics, with no Supervisor.
    agentic_lm: bool
    max_lm_research_tasks: int = Field(ge=1, le=12)  # sub-agent tasks in one round


class InputsSettings(BaseModel):
    """Which analyses a report is built on, and whether a missing or out-of-date one is run first
    (``app.agents.prerequisites``). The agents only ever read stored results."""

    model_config = ConfigDict(extra="forbid")

    auto_run: bool  # run a missing or stale analysis before the agents start
    # A run is stale when something it read changed after it started (a document, an extraction,
    # a correction, the loan scenario, a labelled line), when an analysis it builds on is newer,
    # or when the settings it used changed. Off, only a missing analysis is run.
    stale_after_input_change: bool
    # In the order to run them. The asset analysis reads the other two, so it comes after them.
    underwriting: list[AnalysisFeature]

    @field_validator("underwriting")
    @classmethod
    def _assets_after_what_it_reads(cls, value: list[AnalysisFeature]) -> list[AnalysisFeature]:
        allowed = {AnalysisFeature.INCOME, AnalysisFeature.CREDIT, AnalysisFeature.ASSETS}
        if not set(value) <= allowed or len(set(value)) != len(value):
            raise ValueError("underwriting inputs are income, credit and assets, each once")
        if AnalysisFeature.ASSETS in value:
            before = value[: value.index(AnalysisFeature.ASSETS)]
            missing = {AnalysisFeature.INCOME, AnalysisFeature.CREDIT} & set(value) - set(before)
            if missing:
                raise ValueError("assets reads income and credit, so they must run before it")
        return value


class JobSettings(BaseModel):
    """How the agents' jobs are treated while they run (``app.agents.jobs``)."""

    model_config = ConfigDict(extra="forbid")

    # A queued or running job that has not reported progress for this long is taken to be lost (the
    # worker stopped), so it no longer stops a new run from being started for the case. Every step
    # of a run reports progress, so a live run never goes this long silent.
    active_window_seconds: int = Field(ge=60, le=3600)


class AgentsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    label: Literal["illustrative", "authoritative"]
    source: str
    priority_by_code: list[PriorityRule] = Field(min_length=1)
    skip_codes: list[str]
    extra_blocked_words: list[str]
    research_questions: list[ResearchQuestion]
    researcher_concurrency: int = Field(ge=1, le=16)
    tools: ToolBudgets
    context: ContextBudgets
    graph: GraphSettings
    inputs: InputsSettings
    jobs: JobSettings

    def priority(self, code: str) -> ReviewPriority:
        for rule in self.priority_by_code:
            if fnmatchcase(code, rule.pattern):
                return rule.priority
        return ReviewPriority.INFORMATION

    def research_question(self, topic: str) -> str | None:
        for rule in self.research_questions:
            if fnmatchcase(topic, rule.pattern):
                return rule.question
        return None


def load_agents_config(path: Path = CONFIG_PATH) -> AgentsConfig:
    return AgentsConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@lru_cache
def get_agents_config() -> AgentsConfig:
    return load_agents_config()
