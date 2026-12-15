"""Output models for the Supervisor and the Researcher's sub-agents (Feature Design 6.5).

The Supervisor plans which findings need research and which sub-agent does it. The guideline
researcher reports what the passages it read say; the what-if analyst describes the scenarios it
tried. None of them calculates: figures come from the what-if tool, with its working, and every
passage ID, quotation and figure they write is checked in code afterwards
(``app.agents.common.research``). A reference that fails a check is removed and the removal is
shown.
"""

from __future__ import annotations

from typing import Literal

from app.prompts.schemas.fields import Schema

SubAgent = Literal["guideline_researcher", "whatif_analyst"]


class ResearchTask(Schema):
    findings: list[str]  # finding IDs such as "F1"
    agent: SubAgent
    ask: str  # a topic or question for the guideline researcher, or what to try for what-if


class SupervisorDecision(Schema):
    tasks: list[ResearchTask]


LmAgent = Literal["guideline_researcher", "regulation_researcher", "whatif_analyst"]
LmChange = Literal["budget", "hardship_duration"]


class LmResearchTask(Schema):
    """One loss mitigation research task: the items code listed, who looks, and what to ask."""

    items: list[str]  # item IDs such as "option:forbearance" or "topic:evaluation_time"
    agent: LmAgent
    ask: str  # a topic or question for a researcher, or what to try for what-if
    change: LmChange | None  # the kind of change a what-if task tries, else null


class LmSupervisorDecision(Schema):
    tasks: list[LmResearchTask]


class ReferenceNote(Schema):
    passage_id: str  # an ID a search or get_passage returned
    summary: str  # what the passage requires, in the researcher's words
    quote: str | None  # an exact piece of the passage, or null


class GuidelineResearchNote(Schema):
    references: list[ReferenceNote]
    facts_to_check: list[str]  # what the case file should show for the guidance to apply
    gaps: list[str]  # what the guidelines searched do not cover


class ScenarioNote(Schema):
    label: str  # for example "with the card paid off"
    figure_refs: list[str]  # the "what_if.<name>" refs the figures come from
    explanation: str  # one or two plain sentences; figures only as the tool returned them


class WhatIfNote(Schema):
    scenarios: list[ScenarioNote]
