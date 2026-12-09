"""The agents' tool and context budgets are settings: in ``config/agents.yaml``, versioned and
labelled (CLAUDE.md rule 4), never numbers buried in code."""

from __future__ import annotations

from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from app.agents.config import CONFIG_PATH, AgentsConfig, get_agents_config


def raw() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    return loaded


def test_the_shipped_config_has_tool_and_context_budgets_with_a_label_and_a_source() -> None:
    config = get_agents_config()

    assert config.label == "illustrative" and config.source
    assert config.version >= "2026-12-01"  # bumped when the budgets were added
    assert config.tools.max_steps >= 1 and config.tools.max_calls_per_step >= 1
    assert config.tools.max_result_chars > config.tools.max_passage_chars > 0
    assert config.context.max_block_chars > 0
    assert config.context.max_notes_chars > 0 and config.context.max_transcript_chars > 0


def test_an_agent_has_its_own_step_budget_or_the_default() -> None:
    tools = get_agents_config().tools

    assert (
        tools.steps_for("guideline_researcher") == tools.max_steps_by_agent["guideline_researcher"]
    )
    assert tools.steps_for("an_agent_with_no_entry") == tools.max_steps


@pytest.mark.parametrize(
    "change",
    [
        {"tools": {"max_steps": 0}},
        {"tools": {"max_calls_per_step": 0}},
        {"tools": {"max_passage_chars": 0}},
        {"tools": {"surprise": 1}},
        {"context": {"max_block_chars": 0}},
        {"context": {"surprise": 1}},
    ],
)
def test_a_budget_that_makes_no_sense_or_is_unknown_is_refused(change: dict[str, Any]) -> None:
    data = raw()
    section, values = next(iter(change.items()))
    data[section] = {**data[section], **values}

    with pytest.raises(ValidationError):
        AgentsConfig.model_validate(data)


def test_loss_mitigation_research_is_agentic_with_its_own_task_limit() -> None:
    config = get_agents_config()

    assert config.graph.agentic_lm is True
    # Enough for a task on every option and every Regulation X topic.
    assert config.graph.max_lm_research_tasks >= 8
    assert "regulation_researcher" in config.tools.max_steps_by_agent


@pytest.mark.parametrize("key", ["agentic_lm", "max_lm_research_tasks"])
def test_the_loss_mitigation_graph_settings_cannot_be_left_out(key: str) -> None:
    data = raw()
    del data["graph"][key]

    with pytest.raises(ValidationError, match=key):
        AgentsConfig.model_validate(data)


def test_a_step_budget_for_an_unknown_agent_name_is_refused() -> None:
    data = raw()
    data["tools"] = {**data["tools"], "max_steps_by_agent": {"planner": 3}}

    with pytest.raises(ValidationError, match="planner"):
        AgentsConfig.model_validate(data)


def test_the_shipped_config_says_how_the_graph_runs() -> None:
    graph = get_agents_config().graph

    assert graph.agentic_underwriting is True  # the copilot plans its research by default
    assert graph.research_rounds == 2  # the plan, then at most one follow-up
    assert graph.max_research_tasks >= 1 and graph.research_concurrency >= 1


@pytest.mark.parametrize(
    "change",
    [
        {"research_rounds": 0},
        {"research_rounds": 4},
        {"max_research_tasks": 0},
        {"research_concurrency": 0},
        {"research_concurrency": 9},
        {"surprise": 1},
    ],
)
def test_a_graph_setting_that_makes_no_sense_or_is_unknown_is_refused(
    change: dict[str, Any],
) -> None:
    data = raw()
    data["graph"] = {**data["graph"], **change}

    with pytest.raises(ValidationError):
        AgentsConfig.model_validate(data)


def test_the_graph_section_cannot_be_left_out() -> None:
    data = raw()
    del data["graph"]

    with pytest.raises(ValidationError, match="graph"):
        AgentsConfig.model_validate(data)


def test_the_shipped_config_runs_missing_analyses_first_with_assets_last() -> None:
    inputs = get_agents_config().inputs

    assert inputs.auto_run is True and inputs.stale_after_input_change is True
    assert [f.value for f in inputs.underwriting] == ["income", "credit", "assets"]


def test_the_inputs_section_cannot_be_left_out() -> None:
    data = raw()
    del data["inputs"]

    with pytest.raises(ValidationError, match="inputs"):
        AgentsConfig.model_validate(data)


def test_a_tool_agent_cannot_make_more_than_a_handful_of_tool_calls() -> None:
    """One report once used 57 guideline searches. Steps times calls per step is the most one tool
    agent can run, so loosening either setting past this fails here and has to be a decision."""
    tools = get_agents_config().tools
    for agent in ("guideline_researcher", "regulation_researcher", "whatif_analyst", "critic"):
        assert tools.steps_for(agent) * tools.max_calls_per_step <= 8, agent


@pytest.mark.parametrize("seconds", [0, 59, 3601])
def test_a_job_window_that_makes_no_sense_is_refused(seconds: int) -> None:
    data = raw()
    data["jobs"] = {"active_window_seconds": seconds}

    with pytest.raises(ValidationError):
        AgentsConfig.model_validate(data)


def test_the_jobs_section_cannot_be_left_out() -> None:
    data = raw()
    del data["jobs"]

    with pytest.raises(ValidationError, match="jobs"):
        AgentsConfig.model_validate(data)
