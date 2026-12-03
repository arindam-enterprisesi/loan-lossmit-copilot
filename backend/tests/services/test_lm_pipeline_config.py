"""The loss mitigation pipeline settings (``config/lm_pipeline.yaml``, research R7).

Which investor uses which rule set, and which checklist the documents stage runs, are settings:
versioned, labelled, and read by code. An investor with no mapping gets no rule set, never a
default.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.db.enums import WaterfallOption
from app.services.analysis_config import get_analysis_config
from app.services.lm_pipeline_config import (
    DEFAULT_PIPELINE_CONFIG_PATH,
    get_pipeline_config,
    load_pipeline_config,
)


def test_the_settings_load_with_a_version_a_label_and_a_source() -> None:
    loaded = get_pipeline_config()
    assert loaded.config.version and loaded.config.label == "illustrative"
    assert "research.md" in loaded.config.source
    use = loaded.use()
    assert (use.kind, use.name, use.version, use.label) == (
        "pipeline_settings",
        "lm_pipeline",
        loaded.config.version,
        "illustrative",
    )
    assert len(use.content_hash) == 64


def test_the_sample_investor_uses_its_rule_set() -> None:
    rules = get_pipeline_config().rule_set_for("Sample Investor A")
    assert rules is not None and rules.config.name == "Sample Investor A"


@pytest.mark.parametrize(
    "investor",
    ["Sample Investor B", "Not held in the SAP replica", "sample investor a", "", None],
)
def test_an_investor_with_no_mapping_has_no_rule_set(investor: str | None) -> None:
    assert get_pipeline_config().rule_set_for(investor) is None


def test_the_checklist_comes_from_the_settings_and_exists() -> None:
    checklist = get_pipeline_config().config.checklist
    found = get_analysis_config().checklists.get(checklist)
    assert found is not None and found.pillar == "loss_mitigation"


def _written(tmp_path: Path, change: dict[str, object]) -> Path:
    data = yaml.safe_load(DEFAULT_PIPELINE_CONFIG_PATH.read_text(encoding="utf-8"))
    path = tmp_path / "lm_pipeline.yaml"
    path.write_text(yaml.safe_dump({**data, **change}), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "change",
    [
        {"surprise": True},
        {"label": "guessed"},
        {"version": ""},
        {"source": ""},
        {"rule_sets": {"Sample Investor A": "no_such_rule_set"}},
        {"checklist": "no-such-checklist@1"},
        {"hypothetical_label": "what if"},
        {"regulation_topics": []},
        {"regulation_topics": [{"id": "a", "when": "sometimes", "question": "Why?"}]},
        {"regulation_topics": [{"id": "a", "when": "always", "question": ""}]},
        {"regulation_topics": [{"id": "a", "when": "always", "question": "Why?"}] * 2},
    ],
)
def test_a_setting_that_cannot_be_used_is_refused(
    tmp_path: Path, change: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        load_pipeline_config(_written(tmp_path, change))


def test_every_option_has_a_name_and_the_what_if_word_is_hypothetical() -> None:
    config = get_pipeline_config().config

    assert set(config.option_claims.names) == {o.value for o in WaterfallOption}
    assert config.option_claims.met_phrases and config.option_claims.negations
    assert config.hypothetical_label == "hypothetical"
    assert {t.when for t in config.regulation_topics} == {"always", "incomplete"}


@pytest.mark.parametrize(
    "change",
    [
        {"names": {"forbearance": ["forbearance"]}},  # an option left without a name
        {"met_phrases": []},
        {"met_phrases": [" "]},
        {"negations": []},
    ],
)
def test_a_wording_check_that_cannot_work_is_refused(
    tmp_path: Path, change: dict[str, object]
) -> None:
    data = yaml.safe_load(DEFAULT_PIPELINE_CONFIG_PATH.read_text(encoding="utf-8"))
    claims = {**data["option_claims"], **change}

    with pytest.raises(ValidationError):
        load_pipeline_config(_written(tmp_path, {"option_claims": claims}))
