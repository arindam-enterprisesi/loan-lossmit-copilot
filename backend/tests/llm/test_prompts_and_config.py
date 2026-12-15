from pathlib import Path

import pytest

from app.llm.config import DEFAULT_CONFIG_PATH, ConfigError, load_llm_config
from app.llm.prompts import PromptError, load_prompt, parse_prompt

from .fakes import fake_config


def test_render_is_strict() -> None:
    template = parse_prompt("t@1", "## system\nS {{a}}\n## user\nU {{ b }}")
    rendered = template.render({"a": 1, "b": "two"})
    assert (rendered.system, rendered.user) == ("S 1", "U two")
    with pytest.raises(PromptError, match="unused"):
        template.render({"a": 1, "b": 2, "c": 3})


def test_user_section_required() -> None:
    with pytest.raises(PromptError, match="user"):
        parse_prompt("t@1", "## system\nonly system")


@pytest.mark.parametrize("bad", ["classify", "classify@0", "Classify@1", "../x@1", "a/b@1"])
def test_prompt_id_must_be_versioned_and_safe(bad: str, tmp_path: Path) -> None:
    with pytest.raises(PromptError):
        load_prompt(bad, tmp_path)


def test_task_resolution_order() -> None:
    config = fake_config(
        pinned={"model": "pinned-model", "max_tokens": 50, "temperature": 0.5},
        elsewhere={"provider": "other", "options": {"effort": "high"}},
    )
    # Unknown task: default provider and its defaults.
    plain = config.for_task("unknown")
    assert (plain.provider, plain.model, plain.temperature) == ("fake", "fake-model", 0.0)
    assert plain.max_tokens == 16000
    assert plain.options == {"effort": "low"}

    pinned = config.for_task("pinned")
    assert (pinned.model, pinned.max_tokens, pinned.temperature) == ("pinned-model", 50, 0.5)

    # A task's model applies only on its own provider.
    switched = config.for_task("pinned", provider="other")
    assert (switched.provider, switched.model) == ("other", "other-default")

    elsewhere = config.for_task("elsewhere")
    assert (elsewhere.provider, elsewhere.model, elsewhere.temperature) == (
        "other",
        "other-default",
        None,
    )
    assert elsewhere.options == {"effort": "high"}

    with pytest.raises(ConfigError):
        config.for_task("unknown", provider="nope")


def test_repo_prompts_and_config_load() -> None:
    assert load_prompt("smoke@1").variables == {"word"}
    assert load_prompt("classify@1").variables == {"type_descriptions", "numbered_lines"}
    config = load_llm_config()
    assert config.label in {"illustrative", "authoritative"}
    assert set(config.providers) == {"anthropic", "bedrock", "gemini", "openai"}
    for provider in config.providers:
        config.for_task("classify", provider=provider)  # every provider resolves
    classify = config.for_task("classify")
    assert classify.provider == "bedrock"
    assert classify.options["effort"] == "low"
    assert config.embeddings is not None
    shipped = load_llm_config(DEFAULT_CONFIG_PATH)  # not a local override
    researcher = shipped.for_task("regulation_researcher")
    assert researcher.max_tokens == 4096 and researcher.options["effort"] == "low"
    assert shipped.for_task("communications_drafter").max_tokens == 4096


@pytest.mark.parametrize(
    ("prompt_id", "variables"),
    [
        ("lm-supervisor@1", {"items", "notes", "round"}),
        ("lm-guide-researcher@3", {"skills", "task", "items", "tool_results", "phase"}),
        ("regulation-researcher@1", {"skills", "task", "items", "tool_results", "phase"}),
        ("lm-whatif-analyst@4", {"skills", "task", "items", "tool_results", "phase"}),
        ("lm-writer@5", {"case", "dossier", "waterfall", "hardship", "guidance", "fixes"}),
        ("lm-critic@1", {"evidence", "code_checks", "draft", "tool_results", "phase"}),
        ("lm-supervisor@2", {"items"}),
        ("lm-guide-researcher@4", {"skills", "task", "items"}),
        ("regulation-researcher@2", {"skills", "task", "items"}),
        ("lm-whatif-analyst@5", {"skills", "task", "items"}),
        ("lm-critic@2", {"evidence", "code_checks", "draft"}),
        ("comms-drafter@1", {"skills", "draft_type", "audience", "sections", "facts", "fixes"}),
    ],
)
def test_the_loss_mitigation_prompts_load_with_their_variables(
    prompt_id: str, variables: set[str]
) -> None:
    prompt = load_prompt(prompt_id)

    assert prompt.variables == variables
    if "skills" in variables:
        assert "{{skills}}" in (prompt.system or "")


def test_the_personal_loan_critic_accepts_the_conditions_the_writer_is_told_to_write() -> None:
    """The Writer words a condition about the officer's own checks "Record the ... check". The
    Critic once flagged exactly those (pl-critic@2), and the redraft dropped them."""
    writer = " ".join((load_prompt("pl-writer@1").system or "").split())
    critic = " ".join((load_prompt("pl-critic@3").system or "").split())
    assert 'written "Record the ... check"' in writer
    assert 'A condition worded "Record the ... check" is addressed to the officer' in critic
    assert "never flag it" in critic


def test_the_personal_loan_agents_are_told_about_the_barbados_summaries() -> None:
    """The Supervisor sends an unrecorded check to the researcher once, and the researcher says a
    Barbados passage is a summary of an outside rule (pl-supervisor@1 skipped these checks)."""
    supervisor = " ".join((load_prompt("pl-supervisor@2").system or "").split())
    researcher = " ".join((load_prompt("pl-researcher@2").system or "").split())
    assert "summaries of Barbados rules" in supervisor
    assert "ask the guideline_researcher once for the Barbados rule behind it" in supervisor
    assert "needs no research" not in supervisor
    assert "It is a short paraphrase for the demo, not the rule itself" in researcher
    assert "are the lender's own and are not summaries of outside rules" in researcher
    assert "read from a Bill" in researcher
    for name in ("pl-supervisor@2", "pl-researcher@2"):
        assert "approve" in (load_prompt(name).system or "")  # the words it forbids are named


def test_the_personal_loan_researcher_is_told_a_long_quotation_loses_the_citation() -> None:
    """Long quotations from the Barbados summaries made the whole citation be dropped."""
    researcher = " ".join((load_prompt("pl-researcher@2").system or "").split())
    assert "never a whole sentence" in researcher
    assert "When unsure, use null" in researcher
