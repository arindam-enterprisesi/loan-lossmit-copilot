"""The communications drafter (Feature Design 9.5, research R14): one model call that writes the
free sections of one draft. It has no tools. Code wrote every other section, chose its skill and
gives it only the facts the draft rests on; code checks what comes back (``services.draft_checks``).
Each call is logged as an agent run, with its skills, on the draft's ``lm_communication`` run.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.logged import call_info, logged
from app.agents.common.skills import get_skills, render_skills
from app.db.enums import AgentRunName, DraftSectionKind
from app.db.models import AnalysisRun
from app.llm.gateway import Gateway, get_gateway
from app.llm.tasks import clean_text
from app.prompts.schemas.communications import DraftSections
from app.services.draft_templates import DraftTemplate

TASK = "communications_drafter"
PROMPT_ID = "comms-drafter@1"


def _sections(template: DraftTemplate, wanted: Sequence[str]) -> str:
    return "\n".join(
        clean_text(f"- {s.id} | at most {s.max_chars} characters | {s.title}: {s.instructions}")
        for s in template.sections
        if s.id in wanted and s.kind is DraftSectionKind.FREE
    )


async def write_sections(
    session: AsyncSession,
    run: AnalysisRun,
    template: DraftTemplate,
    facts: Sequence[Mapping[str, str]],
    wanted: Sequence[str],
    *,
    fixes: str = "(none)",
    gateway: Gateway | None = None,
) -> dict[str, str] | None:
    """The text written for each wanted section that came back, or ``None`` if the drafter failed
    (the attempt is in the run log either way)."""
    skills = get_skills().select(AgentRunName.COMMUNICATIONS_DRAFTER.value, template.type.value)

    async def work() -> tuple[dict[str, Any], dict[str, Any]]:
        call = await (gateway or get_gateway()).run(
            TASK,
            PROMPT_ID,
            {
                "skills": render_skills(skills),
                "draft_type": template.type.value,
                "audience": "borrower" if template.borrower_facing else "internal",
                "sections": _sections(template, wanted),
                "facts": "\n".join(clean_text(f"- {f['ref']}: {f['value']}") for f in facts)
                or "(none)",
                "fixes": clean_text(fixes),
            },
            DraftSections,
        )
        written: dict[str, str] = {}
        for item in call.output.sections:
            if item.id in wanted and item.text.strip():
                written.setdefault(item.id, item.text.strip())
        info = {**call_info(call), "skills": [s.id for s in skills]}
        return {"sections": written}, info

    output = await logged(session, run, AgentRunName.COMMUNICATIONS_DRAFTER, work, {})
    return None if output is None else output["sections"]
