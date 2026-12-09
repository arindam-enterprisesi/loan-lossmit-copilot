"""The case communications, as in contracts/openapi.yaml.

A recorded review or release says a person did that to one version; it is not a decision, and the
system sends nothing.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.schemas.jobs import JobOut
from app.db.enums import DraftActionKind, DraftOrigin, DraftSectionKind, DraftType

DraftState = Literal["writing", "failed", "draft", "reviewed", "released"]
ReleaseBlocker = Literal[
    "not_reviewed", "failed_checks", "out_of_date", "on_hold", "second_review_outstanding"
]


class DraftCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: DraftType


class DraftSectionEditIn(BaseModel):
    """A person's text for one free section, and the version they were looking at."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=4000)
    version: int = Field(ge=1)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("a section needs text")
        return value


class DraftVersionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)


class DraftAccepted(BaseModel):
    job: JobOut
    draft_id: uuid.UUID


class DraftJobAccepted(BaseModel):
    job: JobOut


class DraftTypeOut(BaseModel):
    type: DraftType
    available: bool
    reason: str | None  # why it cannot be drafted yet
    draft_id: uuid.UUID | None


class DraftSummaryOut(BaseModel):
    id: uuid.UUID
    type: DraftType
    state: DraftState
    writing: bool
    out_of_date: bool
    version: int | None


class DraftListOut(BaseModel):
    types: list[DraftTypeOut]
    drafts: list[DraftSummaryOut]
    notice: str


class DraftSectionOut(BaseModel):
    id: str
    kind: DraftSectionKind
    title: str
    text: str
    editable: bool
    max_chars: int | None


class DraftFactOut(BaseModel):
    """A figure, date or list line a written section may repeat."""

    ref: str
    value: str
    working: str


class DraftCheckOut(BaseModel):
    section: str
    check: str
    detail: str
    regenerated: bool  # the section was written a second time because a check failed
    flagged: bool  # still unresolved: holds back the release


class DraftActionOut(BaseModel):
    kind: DraftActionKind
    version: int
    by: uuid.UUID
    at: datetime
    current: bool  # recorded on the latest version, and that version is not out of date


class DraftHistoryOut(BaseModel):
    version: int
    origin: DraftOrigin
    by: uuid.UUID | None
    at: datetime


class DraftTemplateOut(BaseModel):
    id: str
    version: str
    label: str
    settings_version: str


class DraftOut(DraftSummaryOut):
    borrower_facing: bool
    template: DraftTemplateOut | None
    sections: list[DraftSectionOut]
    facts: list[DraftFactOut]
    check_results: list[DraftCheckOut]
    release_blockers: list[ReleaseBlocker]
    actions: list[DraftActionOut]
    history: list[DraftHistoryOut]
    job: JobOut | None  # the latest writing of this draft
    notice: str


class DraftReleaseOut(BaseModel):
    copy_text: str
    notice: str
    draft: DraftOut
