"""The second review of a loss mitigation recommendation (spec 002 user story 6, FR-047).

Code decides whether a second, different reviewer is needed, from versioned settings
(``lm_pipeline.yaml``). A record counts only for the report version and the effective waterfall it
names, and only while that report is current; every other record stays visible as earlier. The state
is computed from the records and never stored. While a second review is outstanding, only the first
reviewer may take an action that changes the rule results, the report or a draft. A review and a
return are records; neither is a decision (rule 3).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ReportKind, SignOffOutcome, SignOffStage, WaterfallStatus
from app.db.models import Report, SignOff, WaterfallResult
from app.services import case_stages, reports
from app.services.lm_pipeline_config import get_pipeline_config
from app.services.security import CurrentUser
from app.services.waterfall_status import effective_status

ReviewState = Literal["not_reviewed", "reviewed", "awaiting_second", "returned"]
OUTSTANDING: tuple[ReviewState, ...] = ("awaiting_second", "returned")
REASONS = {
    "overridden_condition": "A rule condition was overridden.",
    "no_home_keeping_option_met": "No option that keeps the borrower in the home has its "
    "conditions met.",
}


class SecondReviewInProgressError(Exception):
    code = "second_review_in_progress"

    def __init__(self) -> None:
        super().__init__(
            "A second review is outstanding. Until it is recorded, only the first reviewer may "
            "change this case."
        )


@dataclass(frozen=True)
class Record:
    sign_off: SignOff
    current: bool  # about the report and waterfall as they are now


@dataclass(frozen=True)
class Review:
    state: ReviewState = "not_reviewed"
    second_required: bool = False
    reasons: list[str] = field(default_factory=list)  # trigger names, as in the settings
    records: list[Record] = field(default_factory=list)  # oldest first, every version
    first: SignOff | None = None  # the newest current first review
    fingerprint: str | None = None  # of the effective waterfall now
    settings_version: str = ""

    @property
    def needed_and_missing(self) -> bool:
        return self.second_required and self.state != "reviewed"


def triggers(rows: Sequence[WaterfallResult]) -> list[str]:
    """Why a second review is needed for this waterfall, under the current settings."""
    cfg = get_pipeline_config().config.second_review
    found: list[str] = []
    for trigger in cfg.triggers:
        if trigger == "overridden_condition":
            hit = any(c.get("override") for r in rows for c in r.conditions)
        else:
            keeping = [r for r in rows if r.option in cfg.home_keeping_options]
            hit = bool(rows) and not any(r.status == WaterfallStatus.MET for r in keeping)
        if hit:
            found.append(trigger)
    return found


def waterfall_fingerprint(rows: Sequence[WaterfallResult]) -> str:
    """The effective waterfall a person sees: each option's status and each condition's, with the
    reason of any override. ``rows`` are in the investor's order."""
    seen = [
        [
            r.option.value,
            r.status.value,
            [
                [c["id"], effective_status(c), (c.get("override") or {}).get("reason")]
                for c in r.conditions
            ],
        ]
        for r in rows
    ]
    return hashlib.sha256(json.dumps(seen).encode("utf-8")).hexdigest()


def _state(current: Sequence[SignOff], required: bool) -> ReviewState:
    """``current`` is oldest first."""
    if not any(s.stage == SignOffStage.FIRST for s in current):
        return "not_reviewed"
    if not required:
        return "reviewed"
    newest = current[-1]
    if newest.stage == SignOffStage.FIRST:
        return "awaiting_second"
    return "returned" if newest.outcome == SignOffOutcome.RETURNED else "reviewed"


async def load(session: AsyncSession, case_id: uuid.UUID) -> Review:
    """Where the review of the newest evaluation's report stands. A case with no loss mitigation
    recommendation is ``not_reviewed`` with nothing required."""
    version = get_pipeline_config().config.version
    run = await reports.latest_waterfall_run(session, case_id)
    if run is None:
        return Review(settings_version=version)
    rows = list(
        await session.scalars(
            sa.select(WaterfallResult)
            .where(WaterfallResult.run_id == run.id)
            .order_by(WaterfallResult.order_no)
        )
    )
    fingerprint = waterfall_fingerprint(rows)
    recorded = list(
        await session.scalars(
            sa.select(SignOff)
            .join(Report, Report.id == SignOff.report_id)
            .where(SignOff.case_id == case_id, Report.kind == ReportKind.LM_RECOMMENDATION)
            .order_by(SignOff.signed_at, SignOff.id)
        )
    )
    shown: Report | None = None
    if recorded:
        shown = await session.scalar(
            sa.select(Report)
            .where(Report.run_id == run.id)
            .order_by(Report.version.desc())
            .limit(1)
        )
        if shown is not None and await case_stages.report_is_out_of_date(session, shown):
            shown = None
    records = [
        Record(
            s,
            shown is not None
            and s.report_id == shown.id
            and s.report_version == shown.version
            and s.basis_fingerprint == fingerprint,
        )
        for s in recorded
    ]
    current = [r.sign_off for r in records if r.current]
    first = next((s for s in reversed(current) if s.stage == SignOffStage.FIRST), None)
    # What a recorded first review said holds: a later change of settings does not reach back.
    reasons = (
        list(first.second_reasons["reasons"])
        if first is not None and first.second_reasons is not None
        else triggers(rows)
    )
    return Review(
        state=_state(current, bool(reasons)),
        second_required=bool(reasons),
        reasons=reasons,
        records=records,
        first=first,
        fingerprint=fingerprint,
        settings_version=version,
    )


async def require_may_change(session: AsyncSession, case_id: uuid.UUID, user: CurrentUser) -> None:
    """Raises while a second review is outstanding and the person is not the first reviewer: the
    change would alter what the second reviewer is looking at."""
    review = await load(session, case_id)
    if (
        review.state in OUTSTANDING
        and review.first is not None
        and review.first.signed_by != uuid.UUID(user.id)
    ):
        raise SecondReviewInProgressError
