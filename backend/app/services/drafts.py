"""The case communications (Feature Design 9, spec 002 FR-037 to FR-044).

Code builds every section but the free ones, one drafter call writes those, and code checks all of
it: a failing section is written once more and then flagged. A person edits or regenerates free
sections, marks a version reviewed and records its release. Every change is a new version, so
nothing is overwritten. A recorded review or release is not a decision, and the system sends
nothing.

A version is out of date once what code would put into it differs from what it holds; a case summary
or a status update also while the latest report is out of date. The functions here commit.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.skills import get_skills
from app.agents.communications import write_sections
from app.agents.config import get_agents_config
from app.db.enums import (
    AnalysisFeature,
    AnalysisStatus,
    DraftActionKind,
    DraftOrigin,
    DraftSectionKind,
    DraftType,
    ReportKind,
    TimingStep,
)
from app.db.models import AnalysisRun, Draft, DraftAction, DraftVersion, Report
from app.llm.gateway import Gateway
from app.services import audit, case_stages, report_writer, reports, second_review, timing_runs
from app.services.case_lock import lock_drafts
from app.services.config_versions import record_config_versions
from app.services.draft_checks import UNWRITTEN_TEXT, DraftCheck, DraftRules
from app.services.draft_templates import (
    DraftTemplate,
    LoadedCommunications,
    LoadedTemplate,
    Rendered,
    fingerprint,
    get_communications,
    load_inputs,
    outstanding_lines,
    render,
    text_hash,
)
from app.services.lm_pipeline_config import get_pipeline_config
from app.services.security import CurrentUser

NOT_SENT = "The system does not send this document."

NOT_REVIEWED = "not_reviewed"
FAILED_CHECKS = "failed_checks"
OUT_OF_DATE = "out_of_date"
SECOND_REVIEW = "second_review_outstanding"
REFUSALS = {
    NOT_REVIEWED: "Mark this version reviewed before recording its release.",
    FAILED_CHECKS: "A check on this version is still unresolved.",
    OUT_OF_DATE: "The case has changed since this version was written. Draft it again.",
    timing_runs.ON_HOLD: "An open timing item holds this release.",
    SECOND_REVIEW: "This letter waits for the second review of the recommendation.",
}

NO_COMPLETENESS = "Completeness has not run for this case."
NOTHING_OUTSTANDING = "Completeness lists no outstanding items."
NO_REPORT = "The case has no report yet."

# A case summary and a status update rest on the report; the missing-document request does not.
NEEDS_REPORT = (DraftType.CASE_SUMMARY, DraftType.BORROWER_STATUS_UPDATE)


class NoSuchSectionError(LookupError):
    """The draft's template has no section with that ID."""


class NotAvailableError(Exception):
    """This communication cannot be drafted yet (FR-038)."""


class FixedSectionError(Exception):
    """Only free sections can be edited or regenerated (FR-039)."""


class DraftConflictError(Exception):
    """The draft is not at the version the person was looking at, or is being written."""


class ReleaseRefusedError(Exception):
    def __init__(
        self, code: str, message: str | None = None, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message or REFUSALS[code])
        self.code, self.details = code, details


class DrafterFailedError(Exception):
    """A section asked for again was not written; the version there is stays."""


@dataclass(frozen=True)
class ActionView:
    kind: DraftActionKind
    version: int
    by: uuid.UUID
    at: Any
    current: bool  # recorded on the latest version, and that version is not out of date


@dataclass(frozen=True)
class DraftView:
    draft: Draft
    version: DraftVersion | None  # None while the first one is being written
    out_of_date: bool
    state: Literal["writing", "draft", "reviewed", "released"]
    blockers: list[str]  # why a release would be refused now
    actions: list[ActionView]
    history: list[DraftVersion]  # oldest first


# --- what is available ---------------------------------------------------------------------------


async def _report(session: AsyncSession, case_id: uuid.UUID) -> Report | None:
    return await reports.latest_report(session, case_id, ReportKind.LM_RECOMMENDATION)


async def availability(session: AsyncSession, case_id: uuid.UUID) -> dict[DraftType, str | None]:
    """For each type, why it cannot be drafted yet, or ``None`` if it can."""
    outstanding = await outstanding_lines(session, case_id, get_communications().config)
    listed = None if outstanding else NOTHING_OUTSTANDING
    if outstanding is None:
        listed = NO_COMPLETENESS
    reported = None if await _report(session, case_id) else NO_REPORT
    return {t: reported if t in NEEDS_REPORT else listed for t in DraftType}


# --- reading -------------------------------------------------------------------------------------


async def get_draft(session: AsyncSession, case_id: uuid.UUID, draft_id: uuid.UUID) -> Draft | None:
    return await session.scalar(
        sa.select(Draft).where(Draft.id == draft_id, Draft.case_id == case_id)
    )


async def list_drafts(session: AsyncSession, case_id: uuid.UUID) -> list[Draft]:
    found = await session.scalars(sa.select(Draft).where(Draft.case_id == case_id))
    order = list(DraftType)
    return sorted(found, key=lambda d: order.index(d.type))


async def versions(session: AsyncSession, draft_id: uuid.UUID) -> list[DraftVersion]:
    found = await session.scalars(
        sa.select(DraftVersion)
        .where(DraftVersion.draft_id == draft_id)
        .order_by(DraftVersion.version)
    )
    return list(found)


async def latest_version(session: AsyncSession, draft_id: uuid.UUID) -> DraftVersion | None:
    return await session.scalar(
        sa.select(DraftVersion)
        .where(DraftVersion.draft_id == draft_id)
        .order_by(DraftVersion.version.desc())
        .limit(1)
    )


async def _render(
    session: AsyncSession, draft: Draft, loaded: LoadedCommunications
) -> tuple[LoadedTemplate, Rendered, str]:
    """What code would put into the draft now, and its fingerprint."""
    template = loaded.templates[draft.type]
    inputs = await load_inputs(session, draft.case_id, loaded.config)
    rendered = render(template.template, inputs, loaded.config)
    return template, rendered, fingerprint(template, loaded, rendered)


async def is_out_of_date(session: AsyncSession, draft: Draft, version: DraftVersion) -> bool:
    _, _, current = await _render(session, draft, get_communications())
    if current != version.input_fingerprint:
        return True
    if draft.type not in NEEDS_REPORT:
        return False
    report = await _report(session, draft.case_id)
    return report is None or await case_stages.report_is_out_of_date(session, report)


async def _actions(session: AsyncSession, draft_id: uuid.UUID) -> list[tuple[DraftAction, int]]:
    rows = await session.execute(
        sa.select(DraftAction, DraftVersion.version)
        .join(DraftVersion, DraftVersion.id == DraftAction.draft_version_id)
        .where(DraftVersion.draft_id == draft_id)
        .order_by(DraftAction.at, DraftAction.id)
    )
    return [(action, number) for action, number in rows]


async def release_blockers(
    session: AsyncSession, draft: Draft, version: DraftVersion, *, out_of_date: bool | None = None
) -> list[str]:
    """Why this version's release cannot be recorded, most basic first. The one place that
    decides it."""
    found: list[str] = []
    reviewed = await session.scalar(
        sa.select(DraftAction.id)
        .where(
            DraftAction.draft_version_id == version.id, DraftAction.kind == DraftActionKind.REVIEWED
        )
        .limit(1)
    )
    if reviewed is None:
        found.append(NOT_REVIEWED)
    if any(check.get("flagged") for check in version.check_results):
        found.append(FAILED_CHECKS)
    if out_of_date is None:
        out_of_date = await is_out_of_date(session, draft, version)
    if out_of_date:
        found.append(OUT_OF_DATE)
    if await timing_runs.holds(session, draft.case_id, TimingStep.RELEASE, draft.type):
        found.append(timing_runs.ON_HOLD)
    if (
        draft.type == DraftType.BORROWER_STATUS_UPDATE
        and (await second_review.load(session, draft.case_id)).needed_and_missing
    ):
        found.append(SECOND_REVIEW)
    return found


async def load_view(session: AsyncSession, draft: Draft) -> DraftView:
    history = await versions(session, draft.id)
    if not history:
        return DraftView(draft, None, False, "writing", [], [], [])
    version = history[-1]
    out_of_date = await is_out_of_date(session, draft, version)
    actions = [
        ActionView(a.kind, number, a.by, a.at, number == version.version and not out_of_date)
        for a, number in await _actions(session, draft.id)
    ]
    recorded = {a.kind for a in actions if a.version == version.version}
    state: Literal["draft", "reviewed", "released"] = "draft"
    if DraftActionKind.RELEASED in recorded:
        state = "released"
    elif DraftActionKind.REVIEWED in recorded:
        state = "reviewed"
    blockers = await release_blockers(session, draft, version, out_of_date=out_of_date)
    return DraftView(draft, version, out_of_date, state, blockers, actions, history)


# --- writing -------------------------------------------------------------------------------------


async def open_draft(
    session: AsyncSession, case_id: uuid.UUID, draft_type: DraftType, user: CurrentUser
) -> Draft:
    """The case's draft of this type, made if there is none. Raises if it cannot be drafted yet.
    Does not commit: the caller holds the drafts' lock until it has queued the writing."""
    await lock_drafts(session, case_id)
    if reason := (await availability(session, case_id))[draft_type]:
        raise NotAvailableError(reason)
    draft = await session.scalar(
        sa.select(Draft).where(Draft.case_id == case_id, Draft.type == draft_type)
    )
    if draft is None:
        run = await report_writer.start_run(
            session, case_id, AnalysisFeature.LM_COMMUNICATION, created_by=uuid.UUID(user.id)
        )
        draft = Draft(case_id=case_id, type=draft_type, run_id=run.id, created_by=run.created_by)
        session.add(draft)
        await session.flush()
    return draft


def free_section(draft_type: DraftType, section_id: str) -> None:
    """Raises unless the section exists in the type's template and is one a person may change."""
    section = get_communications().templates[draft_type].template.section(section_id)
    if section is None:
        raise NoSuchSectionError(section_id)
    if section.kind is not DraftSectionKind.FREE:
        raise FixedSectionError(section_id)


def _rules(
    template: DraftTemplate, loaded: LoadedCommunications, facts: Sequence[Mapping[str, str]]
) -> DraftRules:
    pipeline = get_pipeline_config().config
    return DraftRules(
        template=template,
        config=loaded.config,
        facts=facts,
        extra_words=get_agents_config().extra_blocked_words,
        option_names=[n for names in pipeline.option_claims.names.values() for n in names],
        hypothetical_label=pipeline.hypothetical_label,
    )


@dataclass(frozen=True)
class _Written:
    texts: dict[str, str]  # the free sections asked for
    regenerated: set[str]  # written a second time because a check failed
    first: list[DraftCheck]  # what failed the first time


async def _write(
    session: AsyncSession,
    run: AnalysisRun,
    rules: DraftRules,
    facts: Sequence[Mapping[str, str]],
    wanted: Sequence[str],
    gateway: Gateway | None,
) -> _Written:
    """Have the drafter write the wanted sections; one that fails a check is written once more."""
    written = await write_sections(session, run, rules.template, facts, wanted, gateway=gateway)
    if written is None:
        return _Written({i: UNWRITTEN_TEXT for i in wanted}, set(), [])
    texts = {i: written.get(i, UNWRITTEN_TEXT) for i in wanted}
    first = [c for i in wanted for c in rules.check(i, texts[i])]
    failing = [i for i in wanted if any(c.section == i for c in first)]
    if failing:
        fixes = "\n".join(f"- {c.section}: {c.check}: {c.detail}" for c in first)
        again = await write_sections(
            session, run, rules.template, facts, failing, fixes=fixes, gateway=gateway
        )
        texts |= again or {}
    return _Written(texts, set(failing), first)


def _results(
    final: Sequence[DraftCheck], regenerated: set[str], first: Sequence[DraftCheck]
) -> list[dict[str, Any]]:
    """What is still wrong (flagged), and what was wrong before a second writing put it right."""
    results = [c.as_json(regenerated=c.section in regenerated) for c in final]
    held = {(c.section, c.check) for c in final}
    repaired = [c for c in first if (c.section, c.check) not in held]
    return results + [c.as_json(regenerated=True, flagged=False) for c in repaired]


async def generate(
    session: AsyncSession,
    draft_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
    section_id: str | None = None,
    gateway: Gateway | None = None,
) -> DraftVersion:
    """Write the draft's next version: every free section, or with ``section_id`` that one, the
    others keeping their text. Either way code builds the rest from the case as it is now."""
    draft = await session.get(Draft, draft_id)
    assert draft is not None
    run = await session.get(AnalysisRun, draft.run_id)
    assert run is not None
    loaded = get_communications()
    template, rendered, current = await _render(session, draft, loaded)
    rules = _rules(template.template, loaded, rendered.facts)
    free = [s.id for s in template.template.sections if s.kind is DraftSectionKind.FREE]
    if section_id is not None:
        free_section(draft.type, section_id)
    wanted = [section_id] if section_id else free

    written = await _write(session, run, rules, rendered.facts, wanted, gateway)
    await session.commit()  # keep the run log, whatever follows
    if section_id is not None and written.texts[section_id] == UNWRITTEN_TEXT:
        raise DrafterFailedError(section_id)

    # Only now the lock: a person's edit made while the drafter worked is read here and kept.
    await lock_drafts(session, draft.case_id)
    latest = await latest_version(session, draft.id)
    if section_id is not None and latest is None:
        raise DraftConflictError("There is no version to change yet.")
    kept = {s["id"]: s["text"] for s in latest.sections} if latest else {}
    sections = []
    for section in rendered.sections:
        if section["kind"] == DraftSectionKind.FREE.value:
            found = written.texts.get(section["id"], kept.get(section["id"], UNWRITTEN_TEXT))
            section = {**section, "text": found, "sha256": text_hash(found)}
        sections.append(section)
    carried = {
        c["section"]
        for c in (latest.check_results if latest else [])
        if c.get("regenerated") and c["section"] not in written.texts
    }
    version = DraftVersion(
        case_id=draft.case_id,
        draft_id=draft.id,
        version=(latest.version + 1) if latest else 1,
        origin=DraftOrigin.REGENERATED if latest else DraftOrigin.GENERATED,
        template_id=template.template.id,
        template_version=template.template.version,
        settings_version=loaded.config.version,
        sections=sections,
        facts=rendered.facts,
        input_fingerprint=current,
        check_results=_results(
            rules.check_all(sections), written.regenerated | carried, written.first
        ),
        created_by=user_id,
    )
    session.add(version)
    uses = [loaded.use(), template.use(), get_skills().use()]
    await record_config_versions(session, uses)
    run.config_versions = {
        **run.config_versions,
        "pipeline_settings": loaded.use().as_json(),
        "templates": template.use().as_json(),
        "skills": get_skills().use().as_json(),
    }
    await report_writer.finish_run(session, run, AnalysisStatus.SUCCEEDED)
    await audit.record(
        session,
        actor_id=None,
        role="worker",
        action="lm.draft_regenerated" if latest else "lm.draft_generated",
        entity_type="draft",
        entity_id=draft.id,
        case_id=draft.case_id,
        after={"type": draft.type.value, "version": version.version, "section": section_id},
    )
    await session.commit()
    return version


# --- what a person does --------------------------------------------------------------------------


async def _at_version(session: AsyncSession, draft: Draft, number: int) -> DraftVersion:
    """Take the drafts' lock and return the latest version, if it is the one the person saw."""
    await lock_drafts(session, draft.case_id)
    latest = await latest_version(session, draft.id)
    if latest is None or latest.version != number:
        raise DraftConflictError("The draft has changed since you opened it. Reload it.")
    return latest


async def _person_did(
    session: AsyncSession,
    user: CurrentUser,
    draft: Draft,
    action: str,
    after: dict[str, Any],
) -> None:
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action=action,
        entity_type="draft",
        entity_id=draft.id,
        case_id=draft.case_id,
        after={"type": draft.type.value, **after},
    )


async def edit_section(
    session: AsyncSession,
    user: CurrentUser,
    draft: Draft,
    section_id: str,
    text: str,
    number: int,
) -> DraftVersion:
    """A person's text for one free section, as a new version, checked again (FR-042)."""
    free_section(draft.type, section_id)
    latest = await _at_version(session, draft, number)
    loaded = get_communications()
    template = loaded.templates[draft.type].template
    sections = [
        {**s, "text": text.strip(), "sha256": text_hash(text.strip())}
        if s["id"] == section_id
        else s
        for s in latest.sections
    ]
    carried = {
        c["section"]
        for c in latest.check_results
        if c.get("regenerated") and c["section"] != section_id
    }
    version = DraftVersion(
        case_id=draft.case_id,
        draft_id=draft.id,
        version=latest.version + 1,
        origin=DraftOrigin.EDITED,
        template_id=latest.template_id,
        template_version=latest.template_version,
        settings_version=latest.settings_version,
        sections=sections,
        facts=latest.facts,
        input_fingerprint=latest.input_fingerprint,
        check_results=_results(
            _rules(template, loaded, latest.facts).check_all(sections), carried, []
        ),
        created_by=uuid.UUID(user.id),
    )
    session.add(version)
    await _person_did(
        session, user, draft, "lm.draft_edited", {"version": version.version, "section": section_id}
    )
    await session.commit()
    return version


async def mark_reviewed(
    session: AsyncSession, user: CurrentUser, draft: Draft, number: int
) -> None:
    """Record that a person reviewed this version. It is not a decision."""
    latest = await _at_version(session, draft, number)
    session.add(
        DraftAction(
            case_id=draft.case_id,
            draft_version_id=latest.id,
            kind=DraftActionKind.REVIEWED,
            by=uuid.UUID(user.id),
            at=datetime.now(UTC),  # not now(): records made in one transaction must still order
        )
    )
    await _person_did(session, user, draft, "lm.draft_reviewed", {"version": number})
    await session.commit()


def copy_text(template: DraftTemplate, sections: Sequence[Mapping[str, Any]]) -> str:
    """The version as one text to copy. A letter shows a heading only above a list; the internal
    summary shows every section's."""
    parts = []
    for s in sections:
        titled = not template.borrower_facing or s["kind"] == DraftSectionKind.LIST.value
        parts.append(f"{s['title']}\n{s['text']}" if titled else str(s["text"]))
    return "\n\n".join(parts)


async def release(session: AsyncSession, user: CurrentUser, draft: Draft, number: int) -> str:
    """Record the release of this version and return its text to copy. Nothing is sent."""
    latest = await _at_version(session, draft, number)
    if blockers := await release_blockers(session, draft, latest):
        if blockers[0] != timing_runs.ON_HOLD:
            raise ReleaseRefusedError(blockers[0])
        held = await timing_runs.holds(session, draft.case_id, TimingStep.RELEASE, draft.type)
        message, details = timing_runs.held_message(held), timing_runs.held_details(held)
        await session.commit()  # keep the items the message names
        raise ReleaseRefusedError(timing_runs.ON_HOLD, message, details)
    session.add(
        DraftAction(
            case_id=draft.case_id,
            draft_version_id=latest.id,
            kind=DraftActionKind.RELEASED,
            by=uuid.UUID(user.id),
            at=datetime.now(UTC),
        )
    )
    await _person_did(session, user, draft, "lm.draft_released", {"version": number})
    await session.commit()
    template = get_communications().templates[draft.type].template
    return copy_text(template, latest.sections)
