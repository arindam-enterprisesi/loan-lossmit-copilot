"""Runtime skills: procedure text an agent is given for the case in hand (research R12).

``config/skills.yaml`` maps an agent and a key that code derived (a waterfall option, the
checklist's outcome, the kind of what-if) to files in ``app/prompts/skills/``. Code selects; no
model asks for a skill. A skill is trusted repository text and goes in the system section of a
prompt; anything about the case stays in tagged data blocks.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, ValidationError

from app.db.enums import AgentRunName
from app.llm.prompts import PROMPTS_DIR
from app.services.analysis_config import ConfigUse, Label, _Strict

SKILLS_DIR = PROMPTS_DIR / "skills"
DEFAULT_SKILLS_PATH = Path(__file__).resolve().parents[2] / "config" / "skills.yaml"

_FRONT = re.compile(r"\A---\n(?P<front>.*?)\n---\n(?P<body>.*)\Z", re.DOTALL)
_NONE = "(no skill applies to this task)"


class SkillsError(ValueError):
    """The skill settings or a skill file cannot be used as written."""


@dataclass(frozen=True)
class Skill:
    id: str  # "<name>@<version>", as the run log shows it
    description: str
    body: str


class AgentSkills(_Strict):
    by: Literal["option", "completeness", "change", "draft_type"]
    map: dict[str, list[str]] = Field(min_length=1)


class SkillsConfig(_Strict):
    version: str = Field(min_length=1)
    label: Label
    source: str = Field(min_length=1)
    agents: dict[AgentRunName, AgentSkills]


class LoadedSkills:
    """The mapping and the skills it names, with a hash over all of their bytes."""

    def __init__(self, config: SkillsConfig, skills: dict[str, Skill], content_hash: str) -> None:
        self.config = config
        self.skills = skills
        self.content_hash = content_hash

    def use(self) -> ConfigUse:
        c = self.config
        return ConfigUse(
            "pipeline_settings", "skills", c.version, c.label, c.source, self.content_hash
        )

    def select(self, agent: str, key: str) -> list[Skill]:
        entry = self.config.agents.get(agent)  # type: ignore[call-overload]
        return [self.skills[i] for i in entry.map.get(key, [])] if entry else []


def _read(skill_id: str, directory: Path) -> tuple[Skill, bytes]:
    path = directory / f"{skill_id}.md"
    if not path.is_file():
        raise SkillsError(f"{skill_id}: there is no skill file {path.name}")
    data = path.read_bytes()
    found = _FRONT.match(data.decode("utf-8").replace("\r\n", "\n"))
    meta = yaml.safe_load(found["front"]) if found else None
    description = str((meta or {}).get("description") or "").strip()
    if found is None or not description:
        raise SkillsError(f"{skill_id}: front matter needs a description")
    body = found["body"].strip()
    if not body:
        raise SkillsError(f"{skill_id}: the skill is empty")
    return Skill(skill_id, description, body), data


def load_skills(path: Path | None = None, directory: Path | None = None) -> LoadedSkills:
    data = (path or DEFAULT_SKILLS_PATH).read_bytes()
    try:
        config = SkillsConfig.model_validate(yaml.safe_load(data))
    except ValidationError as exc:
        raise SkillsError(str(exc)) from exc
    digest = hashlib.sha256(data)
    skills: dict[str, Skill] = {}
    named = sorted({i for a in config.agents.values() for ids in a.map.values() for i in ids})
    for skill_id in named:
        skill, raw = _read(skill_id, directory or SKILLS_DIR)
        skills[skill_id] = skill
        digest.update(raw.replace(b"\r\n", b"\n"))
    return LoadedSkills(config, skills, digest.hexdigest())


@lru_cache
def get_skills() -> LoadedSkills:
    return load_skills()


def select(agent: str, key: str, loaded: LoadedSkills | None = None) -> list[Skill]:
    """The skills ``agent`` is given for ``key``; none if nothing is mapped."""
    return (loaded or get_skills()).select(agent, key)


def select_all(agent: str, keys: Iterable[str], loaded: LoadedSkills | None = None) -> list[Skill]:
    """The skills for several keys, in the order of the keys, each once."""
    found: dict[str, Skill] = {}
    for key in keys:
        for skill in select(agent, key, loaded):
            found.setdefault(skill.id, skill)
    return list(found.values())


def render_skills(skills: Iterable[Skill]) -> str:
    """The text a prompt's ``{{skills}}`` takes."""
    return "\n\n".join(f"Skill {s.id}\n{s.body}" for s in skills) or _NONE
