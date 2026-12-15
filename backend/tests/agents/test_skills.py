"""Runtime skills (research R12): procedure text chosen by code, never by a model.

A skill sits in the system section of a prompt, so it must hold procedure only: no figure, no
period, no blocked wording and no statement of what a guide or regulation says.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from app.agents.common.guardrails import blocked_words
from app.agents.common.skills import (
    SKILLS_DIR,
    SkillsError,
    load_skills,
    render_skills,
    select,
    select_all,
)
from app.agents.config import get_agents_config
from app.db.enums import CompletenessOverall, DraftType, WaterfallOption
from app.llm.prompts import PromptError, load_prompt
from app.services.rules_engine import evaluate
from tests.golden.test_rules_golden import RULES, inputs

SKILL_FILES = sorted(SKILLS_DIR.glob("*.md"))
OPTIONS = [option.value for option in WaterfallOption]


def ids(agent: str, key: str) -> list[str]:
    return [skill.id for skill in select(agent, key)]


@pytest.mark.parametrize("option", OPTIONS)
def test_every_option_has_an_investor_guide_skill(option: str) -> None:
    slug = option.replace("_", "-")
    assert ids("guideline_researcher", option) == [f"lm-investor-{slug}@1"]


@pytest.mark.parametrize("overall", [o.value for o in CompletenessOverall])
def test_every_completeness_outcome_has_a_regulation_skill(overall: str) -> None:
    expected = "complete" if overall == "complete" else "incomplete"
    assert ids("regulation_researcher", overall) == [f"regx-{expected}-application@1"]


@pytest.mark.parametrize("kind", [k.value for k in DraftType])
def test_every_draft_type_has_a_skill(kind: str) -> None:
    assert len(ids("communications_drafter", kind)) == 1


@pytest.mark.parametrize(
    ("change", "skill"),
    [("budget", "whatif-budget-change@1"), ("hardship_duration", "whatif-hardship-duration@1")],
)
def test_every_kind_of_what_if_has_a_skill(change: str, skill: str) -> None:
    assert ids("whatif_analyst", change) == [skill]


def test_selecting_is_pure_and_an_unknown_key_selects_nothing() -> None:
    first = select("guideline_researcher", "forbearance")
    assert select("guideline_researcher", "forbearance") == first
    assert select("guideline_researcher", "refinance") == []
    assert select("writer", "forbearance") == []


def test_several_keys_select_each_skill_once() -> None:
    found = select_all("regulation_researcher", ["incomplete", "needs_review", "incomplete"])
    assert [s.id for s in found] == ["regx-incomplete-application@1"]


def test_angelas_reached_options_and_incomplete_checklist_select_their_skills() -> None:
    reached = [o.option for o in evaluate(RULES, inputs()).options if o.status != "not_reached"]

    assert [s.id for s in select_all("guideline_researcher", reached)] == [
        "lm-investor-repayment-plan@1",
        "lm-investor-forbearance@1",
        "lm-investor-payment-deferral@1",
        "lm-investor-loan-modification@1",
    ]
    assert ids("regulation_researcher", "incomplete") == ["regx-incomplete-application@1"]


def test_every_mapped_skill_file_exists_and_every_file_is_mapped() -> None:
    loaded = load_skills()
    mapped = {
        skill_id
        for agent in loaded.config.agents.values()
        for names in agent.map.values()
        for skill_id in names
    }
    assert mapped == {path.stem for path in SKILL_FILES} == set(loaded.skills)
    assert all(skill.description and skill.body for skill in loaded.skills.values())


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.stem)
def test_a_skill_body_has_no_figure_and_no_blocked_wording(path: Path) -> None:
    skill = load_skills().skills[path.stem]
    text = f"{skill.description}\n{skill.body}"
    assert re.search(r"\d", text) is None
    assert blocked_words(text, get_agents_config().extra_blocked_words) == []


def test_a_skill_is_placed_in_a_prompt_with_its_name() -> None:
    text = render_skills(select("whatif_analyst", "budget"))
    assert text.startswith("Skill whatif-budget-change@1")
    assert render_skills([]) == "(no skill applies to this task)"


def test_a_skill_file_is_not_a_prompt() -> None:
    for prompt_id in ("skills/whatif-budget-change@1", "whatif-budget-change@1"):
        with pytest.raises(PromptError):
            load_prompt(prompt_id)


def test_the_recorded_version_changes_when_a_skill_changes(tmp_path: Path) -> None:
    config = tmp_path / "skills.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "version": "t1",
                "label": "illustrative",
                "source": "test",
                "agents": {"whatif_analyst": {"by": "change", "map": {"budget": ["a@1"]}}},
            }
        ),
        encoding="utf-8",
    )
    skill = tmp_path / "a@1.md"
    skill.write_text("---\ndescription: one\n---\nDo this.\n", encoding="utf-8")
    before = load_skills(config, tmp_path)
    skill.write_text("---\ndescription: one\n---\nDo that.\n", encoding="utf-8")
    after = load_skills(config, tmp_path)

    assert before.use().kind == "pipeline_settings"
    assert (before.use().name, before.use().version) == ("skills", "t1")
    assert before.use().content_hash != after.use().content_hash


@pytest.mark.parametrize(
    ("mapping", "body", "message"),
    [
        ({"budget": ["missing@1"]}, "---\ndescription: d\n---\nText.\n", "no skill file"),
        ({"budget": ["a@1"]}, "Text with no front matter.\n", "description"),
        ({"budget": ["a@1"]}, "---\ndescription: d\n---\n\n", "empty"),
    ],
)
def test_a_skill_that_cannot_be_used_as_written_fails_to_load(
    tmp_path: Path, mapping: dict[str, list[str]], body: str, message: str
) -> None:
    config = tmp_path / "skills.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "version": "t1",
                "label": "illustrative",
                "source": "test",
                "agents": {"whatif_analyst": {"by": "change", "map": mapping}},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "a@1.md").write_text(body, encoding="utf-8")
    with pytest.raises(SkillsError, match=message):
        load_skills(config, tmp_path)
