"""What a borrower is told about their own files before they send an application. No model.

Reading has already happened; this only looks at the result. There are two kinds of finding. A
required document that is not there stops submit. A warning (too old, expired, not enough) does
not: the borrower may send it anyway and a person checks, so a misread date cannot trap anyone.
Nothing here compares the borrower's answers with their documents: that stays with staff.

Hardship requests are not assessed: they count as received at the first upload.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import DocumentStatus, FlagStatus
from app.db.models import Case, Document, Flag
from app.services import pl_inputs
from app.services.analysis_config import get_analysis_config
from app.services.case_facts import load_case_documents
from app.services.completeness import Profile, evaluate
from app.services.credit_policy import get_pack
from app.services.personal_loan import DOCUMENT_AGE
from app.services.portal_config import RequiredDocument, get_portal_config

# The file itself cannot be opened or read (DI-W703: a scan too poor to read on every page).
FILE_PROBLEMS = ("DI-E201", "DI-E301", "DI-W703")
State = Literal["reading", "unreadable", "type_needed", "accepted", "not_needed"]


@dataclass(frozen=True)
class FileNote:
    state: State
    message: str


@dataclass(frozen=True)
class Concern:
    key: str
    message: str


@dataclass(frozen=True)
class Intake:
    files: dict[uuid.UUID, FileNote]
    missing: tuple[RequiredDocument, ...]
    warnings: tuple[Concern, ...]

    @property
    def reading(self) -> int:
        return sum(1 for note in self.files.values() if note.state == "reading")


def _note(document: Document, unreadable: set[uuid.UUID], wanted: set[str]) -> FileNote:
    say = get_portal_config().intake_messages
    kind = document.doc_type or document.declared_type
    if document.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING):
        return FileNote("reading", say["reading"])
    if document.id in unreadable:
        return FileNote("unreadable", say["unreadable"])
    if document.status == DocumentStatus.TYPE_NEEDED or kind is None:
        return FileNote("type_needed", say["type_needed"])
    if kind not in wanted:
        return FileNote("not_needed", say["not_needed"])
    # Our own reader failing (a model outage, say) is not the borrower's problem.
    if document.status == DocumentStatus.FAILED:
        return FileNote("accepted", say["team_checks"])
    return FileNote("accepted", say["accepted"])


def _long(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


async def _personal_loan_warnings(
    session: AsyncSession, documents: list[Document], today: date
) -> list[Concern]:
    """The age limits of the credit policy, counted to today, the day it would be submitted."""
    say = get_portal_config().intake_messages
    read = await pl_inputs.read_documents(session, documents)
    warnings: list[Concern] = []
    for kind, _, _, key, name in DOCUMENT_AGE:
        dated = pl_inputs.newest_date(read.get(kind, []), pl_inputs.DATED[kind])
        limit = get_pack().value(key, today)
        if dated is not None and limit is not None and (today - dated).days > limit:
            message = say["too_old"].format(name=name, dated=_long(dated), limit=limit)
            warnings.append(Concern(key, message))
    identity = read.get("national_id", []) + read.get("passport", [])
    expires = pl_inputs.newest_date(identity, ("expiry_date",))
    if expires is not None and expires < today:
        warnings.append(Concern("identity_expired", say["expired"].format(date=_long(expires))))
    return warnings


def _plain(reason: str, noun: str) -> str:
    """The checklist's reason without the noun it repeats: the label in front already says it."""
    return reason.removeprefix(f"{noun.capitalize()}: ").replace(f"; {noun}: ", "; ")


async def _mortgage_warnings(
    session: AsyncSession,
    case: Case,
    answers: Mapping[str, Any],
    checklist_id: str,
    wanted: set[str],
    today: date,
) -> list[Concern]:
    """Where the mortgage checklist is only partly met, for the documents the borrower sends.

    Every file counts as theirs here: whether the name on it matches is for staff to judge, and
    a differently spelled name must not hide that there are too few months."""
    say = get_portal_config().intake_messages
    config = get_analysis_config()
    checklist = config.checklists.checklists[checklist_id]
    name = str(answers.get("full_name") or "").strip() or "Borrower"
    documents = [replace(d, borrower=name) for d in await load_case_documents(session, case.id)]
    outcome = evaluate(checklist, config.checklists, Profile([name], today), documents)
    nouns = {item.id: item.noun for item in checklist.items if item.doc_type in wanted}
    return [
        Concern(
            i.item_id,
            say["not_enough"].format(label=i.label, reason=_plain(i.reason, nouns[i.item_id])),
        )
        for i in outcome.items
        if i.item_id in nouns and i.status == "partial"
    ]


async def assess(
    session: AsyncSession,
    case: Case,
    kind: str,
    documents: Sequence[Document],
    answers: Mapping[str, Any],
    *,
    mortgage_checklist: str,
    today: date,
) -> Intake:
    """``documents`` are those in use: a file set aside is not looked at."""
    if kind == "hardship":
        return Intake({}, (), ())
    required = get_portal_config().products[kind].documents
    wanted = {t for spec in required for t in spec.types}
    unreadable = set(
        await session.scalars(
            sa.select(Flag.entity_id).where(
                Flag.case_id == case.id,
                Flag.code.in_(FILE_PROBLEMS),
                Flag.status == FlagStatus.OPEN,
            )
        )
    )
    files = {d.id: _note(d, unreadable, wanted) for d in documents}
    have = {d.doc_type or d.declared_type for d in documents if files[d.id].state == "accepted"}
    missing = tuple(spec for spec in required if not have.intersection(spec.types))
    if kind == "personal_loan":
        warnings = await _personal_loan_warnings(session, list(documents), today)
    else:
        warnings = await _mortgage_warnings(
            session, case, answers, mortgage_checklist, wanted, today
        )
    return Intake(files, missing, tuple(warnings))
