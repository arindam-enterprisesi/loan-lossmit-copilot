"""No loss mitigation file or message uses a decision word (SC-005, CLAUDE.md rule 3, task T103).

This part reads what is written down: the draft templates, the skills, the timing rule titles and
the text held in the loss mitigation code, where API messages and report and log wording come from.
What a whole run produces is scanned in ``tests/db/test_lm_traceability.py``. Detection phrase
lists (``lm_pipeline.yaml``, ``communications.yaml``, ``agents.yaml``) and the prompts' own
sentences banning the words are not scanned: they have to name what they catch.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.agents.common.guardrails import blocked_words
from app.agents.common.skills import SKILLS_DIR
from app.agents.config import get_agents_config

BACKEND = Path(__file__).resolve().parents[2]
TEMPLATES = sorted((BACKEND / "config/templates/lm").glob("*.yaml"))
SKILLS = sorted(SKILLS_DIR.glob("*.md"))
MODULES = [
    "agents/communications.py",
    "agents/jobs.py",
    "agents/loss_mitigation/case.py",
    "agents/loss_mitigation/checks.py",
    "agents/loss_mitigation/critic.py",
    "agents/loss_mitigation/final_wording.py",
    "agents/loss_mitigation/graph.py",
    "agents/loss_mitigation/guide_researcher.py",
    "agents/loss_mitigation/pipeline.py",
    "agents/loss_mitigation/regulation_researcher.py",
    "agents/loss_mitigation/run.py",
    "agents/loss_mitigation/subagent.py",
    "agents/loss_mitigation/supervisor.py",
    "agents/loss_mitigation/whatif_analyst.py",
    "agents/tools/lm.py",
    "agents/tools/what_if.py",
    "api/routers/compliance_clock.py",
    "api/routers/drafts.py",
    "api/routers/hardship.py",
    "api/routers/intake.py",
    "api/routers/lm_pipeline.py",
    "api/routers/lm_recommendation.py",
    "services/case_events.py",
    "services/case_log.py",
    "services/case_pipeline.py",
    "services/case_stages.py",
    "services/draft_checks.py",
    "services/draft_templates.py",
    "services/drafts.py",
    "services/recommendation_runs.py",
    "services/review_conditions.py",
    "services/second_review.py",
    "services/timing.py",
    "services/timing_runs.py",
]


def words(text: str) -> list[str]:
    return blocked_words(text, get_agents_config().extra_blocked_words)


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def literals(source: str) -> Iterator[tuple[int, str]]:
    """Every string in a module's code, with its line. Docstrings are notes for developers."""
    tree = ast.parse(source)
    notes = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in notes:
            yield node.lineno, node.value


def test_the_scan_catches_a_decision_word_in_a_message_and_skips_a_docstring() -> None:
    found = list(literals('"""Never approve."""\nraise ApiError(409, "x", "Not eligible")\n'))

    assert [text for _, text in found if words(text)] == ["Not eligible"]


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_a_draft_template_holds_no_decision_word(path: Path) -> None:
    for text in strings(yaml.safe_load(path.read_text(encoding="utf-8"))):
        assert words(text) == [], text


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.stem)
def test_a_skill_holds_no_decision_word(path: Path) -> None:
    assert words(path.read_text(encoding="utf-8")) == []


def test_a_timing_rule_title_holds_no_decision_word() -> None:
    config = yaml.safe_load((BACKEND / "config/timing_rules.yaml").read_text(encoding="utf-8"))
    titles = [rule["title"] for rule in config["rules"]]

    assert titles and [t for t in titles if words(t)] == []


@pytest.mark.parametrize("module", MODULES)
def test_no_text_in_the_loss_mitigation_code_holds_a_decision_word(module: str) -> None:
    source = (BACKEND / "app" / module).read_text(encoding="utf-8")

    assert [(line, text) for line, text in literals(source) if words(text)] == []


def test_the_templates_and_skills_are_there_to_be_scanned() -> None:
    assert len(TEMPLATES) == 3 and len(SKILLS) >= 13
