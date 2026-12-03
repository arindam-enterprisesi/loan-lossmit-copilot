"""The loss mitigation pipeline settings, read from ``backend/config/lm_pipeline.yaml``.

Versioned and labelled like every other setting (rule 4), validated strictly, and recorded on each
pipeline pass with a hash of the file's bytes. Nothing here is a calculation or a model call.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, field_validator, model_validator

from app.db.enums import WaterfallOption
from app.services.analysis_config import ConfigUse, Label, _Strict, get_analysis_config
from app.services.rules_config import RULE_SETS_DIR, LoadedRuleSet, load_rule_set

DEFAULT_PIPELINE_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "lm_pipeline.yaml"


class OptionClaims(_Strict):
    """The wording check on "conditions are met" (research R11): which words name an option, which
    phrases claim its conditions are met, and which phrases only look as if they do."""

    names: dict[str, list[str]] = Field(min_length=1)  # option -> how text names it
    met_phrases: list[str] = Field(min_length=1)
    negations: list[str] = Field(min_length=1)  # taken out of a sentence before looking

    @model_validator(mode="after")
    def _every_option_has_a_name(self) -> OptionClaims:
        options = {o.value for o in WaterfallOption}
        if set(self.names) != options:
            raise ValueError(f"names needs exactly the options: {', '.join(sorted(options))}")
        listed = [*self.names.values(), self.met_phrases, self.negations]
        if any(not found or any(not p.strip() for p in found) for found in listed):
            raise ValueError("every list of phrases needs at least one, and none may be blank")
        return self


class RegulationTopic(_Strict):
    """One thing the Regulation X researcher looks up, and the cases it is looked up for."""

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    when: Literal["always", "incomplete", "delinquent"]
    question: str = Field(min_length=1)


class PipelineConfig(_Strict):
    version: str = Field(min_length=1)
    label: Label
    source: str = Field(min_length=1)
    rule_sets: dict[str, str]  # investor name on the loan record -> rule set file name
    checklist: str  # name@version, in checklists.yaml
    option_claims: OptionClaims
    hypothetical_label: str = Field(pattern=r"^[a-z]+$")  # the word that marks a what-if figure
    regulation_topics: list[RegulationTopic] = Field(min_length=1)

    @field_validator("regulation_topics")
    @classmethod
    def _topic_ids_are_unique(cls, value: list[RegulationTopic]) -> list[RegulationTopic]:
        if len({t.id for t in value}) != len(value):
            raise ValueError("two regulation topics have the same id")
        return value

    @model_validator(mode="after")
    def _names_things_that_exist(self) -> PipelineConfig:
        for investor, name in self.rule_sets.items():
            if not (RULE_SETS_DIR / f"{name}.yaml").is_file():
                raise ValueError(f"{investor}: there is no rule set {name!r}")
        if get_analysis_config().checklists.get(self.checklist) is None:
            raise ValueError(f"there is no checklist {self.checklist!r}")
        return self


class LoadedPipelineConfig:
    """The settings with the hash of their file, so a pass can record exactly what it used."""

    def __init__(self, config: PipelineConfig, content_hash: str) -> None:
        self.config = config
        self.content_hash = content_hash

    def use(self) -> ConfigUse:
        c = self.config
        return ConfigUse(
            "pipeline_settings", "lm_pipeline", c.version, c.label, c.source, self.content_hash
        )

    def rule_set_for(self, investor: str | None) -> LoadedRuleSet | None:
        """The investor's rule set, or ``None``. There is no default: the name must match."""
        name = self.config.rule_sets.get(investor or "")
        return load_rule_set(name) if name else None


def load_pipeline_config(path: Path | None = None) -> LoadedPipelineConfig:
    data = (path or DEFAULT_PIPELINE_CONFIG_PATH).read_bytes()
    config = PipelineConfig.model_validate(yaml.safe_load(data))
    return LoadedPipelineConfig(config, hashlib.sha256(data).hexdigest())


@lru_cache
def get_pipeline_config() -> LoadedPipelineConfig:
    return load_pipeline_config()
