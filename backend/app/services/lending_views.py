"""What the screens show: one file for staff, one application for the borrower, and the
dashboard. Reading only, apart from rerunning the checks so a file is never stale.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import (
    CaseStatus,
    DocumentStatus,
    DraftActionKind,
    EvaluationMode,
    ExceptionStatus,
    FlagStatus,
    Outcome,
    Pillar,
    Product,
    ProposalStatus,
    RequestStatus,
)
from app.db.models import (
    AgentRun,
    Application,
    ApplicationOutcome,
    ApplicationVersion,
    Case,
    Document,
    Draft,
    DraftAction,
    DraftVersion,
    FileNote,
    Flag,
    InformationRequest,
    Job,
    LoanMatchRequest,
    PolicyEvaluation,
    PolicyException,
    ServicingAccount,
    User,
)
from app.services import pl_inputs, pl_memo, pl_underwriting, portal
from app.services.case_status import BORROWER_LABEL
from app.services.cases import staff_may_see
from app.services.credit_policy import get_pack
from app.services.draft_templates import get_communications
from app.services.drafts import copy_text
from app.services.portal_config import get_portal_config
from app.services.security import CurrentUser

BORROWER_DOCUMENT_STATUS = {
    DocumentStatus.UPLOADED: "Received",
    DocumentStatus.PROCESSING: "Being read",
    DocumentStatus.TYPE_NEEDED: "Received",
    DocumentStatus.NEEDS_REVIEW: "Received",
    DocumentStatus.REVIEWED: "Received",
    DocumentStatus.FAILED: "Could not be read",
}


def _money(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def _case(case: Case) -> dict[str, Any]:
    status = CaseStatus(case.status)
    label = "Open" if status == CaseStatus.OPEN else BORROWER_LABEL[status]
    if case.pillar == Pillar.LOSS_MITIGATION and status == CaseStatus.DRAFT:
        label = "Started, not submitted"
    return {
        "id": str(case.id),
        "case_ref": case.case_ref,
        "title": case.title,
        "pillar": case.pillar.value,
        "product": case.product.value,
        "kind": portal.kind_of(case),
        "market": case.market.value,
        "currency": "BBD" if case.product == Product.PERSONAL_LOAN else "USD",
        "source": case.source.value,
        "status": status.value,
        "status_label": label,
        "borrower_names": case.borrower_names or [],
        "created_at": case.created_at.isoformat(),
        "last_activity_at": case.last_activity_at.isoformat(),
    }


async def _all_documents(session: AsyncSession, case_id: uuid.UUID) -> list[Document]:
    rows = await session.scalars(
        sa.select(Document)
        .where(Document.case_id == case_id)
        .order_by(Document.created_at)
        .execution_options(include_set_aside=True)
    )
    return list(rows)


def _still_needed(case: Case, documents: list[Document]) -> list[dict[str, Any]]:
    in_use = [d for d in documents if d.set_aside_at is None]
    return [
        {
            "key": spec.key,
            "label": spec.label,
            "types": spec.types,
            "provided": any((d.doc_type or d.declared_type) in spec.types for d in in_use),
        }
        for spec in get_portal_config().products[portal.kind_of(case)].documents
    ]


async def borrower_view(
    session: AsyncSession, case: Case, application: Application
) -> dict[str, Any]:
    await pl_underwriting.expire_terms(session, case)
    documents = await _all_documents(session, case.id)
    _, answers = await pl_inputs.latest_answers(session, case.id)
    request = await session.scalar(
        sa.select(InformationRequest).where(
            InformationRequest.case_id == case.id,
            InformationRequest.status == RequestStatus.OPEN,
        )
    )
    proposals = await pl_underwriting.proposals_of(session, case.id)
    sent = next((p for p in proposals if p.status == ProposalStatus.SENT), None)
    terms = None
    if sent is not None:
        last = pl_underwriting.terms_expire_on(sent)
        terms = {
            "answer_by": last.isoformat() if last else None,
            "requested": {
                "amount": _money(application.amount),
                "term_months": application.term_months,
            },
            "revised": {
                "amount": _money(sent.amount),
                "term_months": sent.term_months,
                "annual_rate": f"{sent.annual_rate:.2f}",
                "instalment": _money(sent.instalment),
                "total_repayable": _money(sent.total_repayable),
            },
            "note": "Accepting these terms does not mean the loan will go ahead. "
            "Our team still reviews your application.",
        }
    info = _case(case)
    may_add = case.status in (CaseStatus.DRAFT, CaseStatus.MORE_INFORMATION_NEEDED)
    intake = await portal.intake_of(session, case) if may_add else None
    needed = _still_needed(case, documents)
    if intake is not None and intake.files:
        # Only a file that can be used counts: not one still being read or unreadable.
        absent = {spec.key for spec in intake.missing}
        needed = [{**n, "provided": n["key"] not in absent} for n in needed]
    return {
        "id": info["id"],
        "case_ref": case.case_ref,
        "kind": info["kind"],
        "label": get_portal_config().products[info["kind"]].label,
        "currency": info["currency"],
        "status": info["status"],
        "status_label": BORROWER_LABEL[CaseStatus(case.status)],
        "amount": _money(application.amount),
        "term_months": application.term_months,
        "purpose": application.purpose,
        "answers": answers,
        "consents_given": sorted(await portal.consents_of(session, case.id)),
        "documents": [
            {
                "id": str(d.id),
                "file_name": d.file_name,
                "type": d.doc_type or d.declared_type,
                "status_label": BORROWER_DOCUMENT_STATUS[d.status],
                "state": note.state
                if (note := (intake.files if intake else {}).get(d.id))
                else None,
                "message": note.message if note else None,
            }
            for d in documents
            # Bank-supplied files are never shown to the borrower.
            if d.set_aside_at is None and d.supplied_by == "borrower"
        ],
        "still_needed": needed,
        "warnings": [
            {"key": w.key, "message": w.message} for w in (intake.warnings if intake else ())
        ],
        "missing_to_submit": (
            await portal.missing_to_submit(session, case, application)
            if case.status == CaseStatus.DRAFT
            else []
        ),
        "request": request.message if request else None,
        "messages": [
            {"body": m.body, "at": m.created_at.isoformat()}
            for m in await portal.messages_of(session, case.id)
        ],
        "revised_terms": terms,
        "can_withdraw": info["kind"] != "hardship"
        and case.status
        not in (CaseStatus.DRAFT, CaseStatus.OUTCOME_RECORDED, CaseStatus.WITHDRAWN),
        "letters": await _released_letters(session, case.id),
    }


async def _released_letters(session: AsyncSession, case_id: uuid.UUID) -> list[dict[str, Any]]:
    """Letters to the borrower whose release a person recorded. Nothing else of a draft."""
    templates = get_communications().templates
    rows = await session.execute(
        sa.select(Draft.type, DraftVersion.sections, DraftAction.at)
        .join(DraftVersion, DraftVersion.draft_id == Draft.id)
        .join(DraftAction, DraftAction.draft_version_id == DraftVersion.id)
        .where(Draft.case_id == case_id, DraftAction.kind == DraftActionKind.RELEASED)
        .order_by(DraftAction.at)
    )
    return [
        {"body": copy_text(templates[kind].template, sections), "at": at.isoformat()}
        for kind, sections, at in rows.all()
        if templates[kind].template.borrower_facing
    ]


async def _names(session: AsyncSession) -> dict[uuid.UUID, str]:
    rows = await session.execute(sa.select(User.id, User.name))
    return {i: n for i, n in rows.all()}


def _noted(note: FileNote | None, names: dict[uuid.UUID, str]) -> dict[str, Any] | None:
    if note is None:
        return None
    return {
        "note": note.note,
        "by": names.get(note.recorded_by),
        "at": note.created_at.isoformat(),
    }


async def _corrections(
    session: AsyncSession, case_id: uuid.UUID, names: dict[uuid.UUID, str]
) -> list[dict[str, Any]]:
    """What staff changed in the borrower's answers: before, after, who and why."""
    versions = await session.scalars(
        sa.select(ApplicationVersion)
        .where(ApplicationVersion.case_id == case_id)
        .order_by(ApplicationVersion.version)
    )
    found: list[dict[str, Any]] = []
    previous: dict[str, Any] = {}
    for row in versions:
        if row.reason is not None:
            found.append(
                {
                    "by": names.get(row.created_by),
                    "at": row.created_at.isoformat(),
                    "reason": row.reason,
                    "changes": [
                        {"field": key, "before": previous.get(key), "after": value}
                        for key, value in row.answers.items()
                        if previous.get(key) != value
                    ],
                }
            )
        previous = row.answers
    return found


def _assessment(assessment: pl_underwriting.Assessment) -> dict[str, Any]:
    result = assessment.evaluation
    return {
        "evaluation_id": str(assessment.row.id),
        "pack_version": assessment.row.pack_version,
        "label": "illustrative",
        "lane": result.lane.value,
        "grade": result.grade,
        "figures": [f.to_json() for f in result.figures],
        "rules": [r.to_view() for r in result.results],
        "comparisons": assessment.facts.comparisons,
        "pending_checks": list(result.pending_checks),
        "second_review_reasons": list(result.second_review_reasons),
        "needs_exception": [r.rule_id for r in result.needing_exception],
        "checks_failed": assessment.facts.documents_failed > 0,
        "documents_pending": assessment.facts.documents_pending,
    }


async def _agents_that_ran(session: AsyncSession, run_id: uuid.UUID) -> list[dict[str, str]]:
    rows = await session.scalars(
        sa.select(AgentRun).where(AgentRun.run_id == run_id).order_by(AgentRun.started_at)
    )
    return [{"agent": r.agent.value, "status": r.status.value} for r in rows]


async def _agents_job(session: AsyncSession, case_id: uuid.UUID) -> dict[str, Any] | None:
    """The newest run of the underwriting copilot, for its progress or its failure."""
    job = await session.scalar(
        sa.select(Job)
        .where(Job.case_id == case_id, Job.kind == "personal_loan_agents")
        .order_by(Job.created_at.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    if job is None:
        return None
    return {
        "status": job.status.value,
        "stage": job.stage,
        "progress": job.progress,
        "error": job.error,
    }


async def staff_file(session: AsyncSession, user: CurrentUser, case: Case) -> dict[str, Any]:
    await pl_underwriting.expire_terms(session, case)
    names = await _names(session)
    notes = await pl_inputs.notes_of(session, case.id)
    documents = await _all_documents(session, case.id)
    application = await session.scalar(sa.select(Application).where(Application.case_id == case.id))
    _, answers = await pl_inputs.latest_answers(session, case.id)
    personal = case.product == Product.PERSONAL_LOAN and application is not None
    assessment = await pl_underwriting.refresh(session, case) if personal else None
    report = await pl_underwriting.latest_report(session, case)
    report_view = None
    if report is not None:
        recorded = await pl_underwriting.recorded_checks(session, case.id)
        report_view = {
            "id": str(report.id),
            "kind": report.kind.value,
            "version": report.version,
            "status": report.status.value,
            "current": await pl_underwriting.memo_is_current(session, case, report),
            "sections": report.sections,
            "guardrails": report.guardrail_results,
            "conditions": [
                {
                    "id": str(c.id),
                    "text": c.text,
                    "edited_text": c.edited_text,
                    "reason": c.reason,
                    "decision": c.decision.value,
                    "priority": c.priority.value,
                    "source": c.source.value,
                    "by": names.get(c.decided_by) if c.decided_by else None,
                    "met": _noted(pl_underwriting.met_note(c, notes, recorded), names),
                }
                for c in await pl_memo.conditions_of(session, report)
            ],
            "agents": await _agents_that_ran(session, report.run_id),
            "sign_offs": [
                {
                    "by": names.get(s.signed_by),
                    "stage": s.stage.value,
                    "outcome": s.outcome.value,
                    "note": s.note,
                    "at": s.signed_at.isoformat(),
                }
                for s in await pl_underwriting.sign_offs_of(session, report)
            ],
        }
    can_record = case.pillar == Pillar.UNDERWRITING
    blockers = (
        {o.value: await pl_underwriting.outcome_blockers(session, user, case, o) for o in Outcome}
        if can_record and case.status not in (CaseStatus.OUTCOME_RECORDED, CaseStatus.WITHDRAWN)
        else {}
    )
    match = await session.scalar(
        sa.select(LoanMatchRequest).where(LoanMatchRequest.case_id == case.id)
    )
    match_view = None
    if match is not None:
        account = (
            await session.get(ServicingAccount, match.account_id) if match.account_id else None
        )
        match_view = {
            "loan_number": match.loan_number,
            "date_of_birth": match.date_of_birth.isoformat(),
            "postal_code": match.postal_code,
            "status": match.status.value,
            "matched_name": account.borrower_name if account else None,
        }
    case_view = _case(case)
    if case.id in await _referred(session):
        case_view["status_label"] = "Referred"
    return {
        "case": case_view,
        "application": None
        if application is None
        else {
            "amount": _money(application.amount),
            "term_months": application.term_months,
            "purpose": application.purpose,
            "submitted_at": application.submitted_at.isoformat()
            if application.submitted_at
            else None,
            "answers": answers,
        },
        "documents": [
            {
                "id": str(d.id),
                "file_name": d.file_name,
                "type": d.doc_type or d.declared_type,
                "status": d.status.value,
                "supplied_by": d.supplied_by.value,
                "set_aside": d.set_aside_at is not None,
                "set_aside_reason": d.set_aside_reason,
            }
            for d in documents
        ],
        "still_needed": _still_needed(case, documents) if application else [],
        "assessment": _assessment(assessment) if assessment else None,
        "points": []
        if assessment is None
        else [
            {
                "key": p.key,
                "title": p.title,
                "subject": p.subject,
                "looked_at": _noted(p.note, names),
            }
            for p in pl_underwriting.points_of(assessment, notes)
        ],
        "debts": []
        if assessment is None or application is None or application.purpose != "debt_consolidation"
        else [
            {
                "key": d["key"],
                "label": d["label"],
                "monthly_payment": _money(d["monthly_payment"]),
                "balance": _money(d["balance"]),
                "paid_off": d["paid_off"],
                "note": d["note"],
            }
            for d in assessment.facts.debts
        ],
        "corrections": await _corrections(session, case.id, names) if application else [],
        "checks": [
            {
                "kind": c.kind.value,
                "result": c.result.value,
                "note": c.note,
                "amount": _money(c.amount),
                "by": names.get(c.recorded_by),
                "at": c.created_at.isoformat(),
            }
            for c in await _checks(session, case.id)
        ],
        "exceptions": [
            {
                "id": str(e.id),
                "rule_id": e.rule_id,
                "reason": e.reason,
                "compensating_factors": e.compensating_factors,
                "expires_on": e.expires_on.isoformat() if e.expires_on else None,
                "status": e.status.value,
                "raised_by": names.get(e.raised_by),
                "mine": e.raised_by == uuid.UUID(user.id),
                "reviewed_by": names.get(e.reviewed_by) if e.reviewed_by else None,
                "return_reason": e.return_reason,
            }
            for e in await pl_underwriting.exceptions_of(session, case.id)
        ],
        "proposals": [
            {
                "amount": _money(p.amount),
                "term_months": p.term_months,
                "annual_rate": f"{p.annual_rate:.2f}",
                "instalment": _money(p.instalment),
                "total_repayable": _money(p.total_repayable),
                "status": p.status.value,
                "inputs_changed": p.inputs_changed,
                "sent_by": names.get(p.sent_by),
                "at": p.created_at.isoformat(),
            }
            for p in await pl_underwriting.proposals_of(session, case.id)
        ],
        "request": await session.scalar(
            sa.select(InformationRequest.message).where(
                InformationRequest.case_id == case.id,
                InformationRequest.status == RequestStatus.OPEN,
            )
        ),
        "messages": [
            {"body": m.body, "at": m.created_at.isoformat()}
            for m in await portal.messages_of(session, case.id)
        ],
        "report": report_view,
        "agents_job": await _agents_job(session, case.id) if personal else None,
        "outcomes": [
            {
                "outcome": o.outcome.value,
                "reasons": o.reasons,
                "by": names.get(o.recorded_by),
                "at": o.created_at.isoformat(),
                "amount": _money(o.amount),
                "term_months": o.term_months,
            }
            for o in await pl_underwriting.outcomes_of(session, case.id)
        ],
        "outcome_blockers": blockers,
        "loan_match": match_view,
    }


async def _checks(session: AsyncSession, case_id: uuid.UUID) -> list[Any]:
    from app.db.models import VerificationCheck

    rows = await session.scalars(
        sa.select(VerificationCheck)
        .where(VerificationCheck.case_id == case_id)
        .order_by(VerificationCheck.created_at)
    )
    return list(rows)


async def _lanes(session: AsyncSession) -> dict[uuid.UUID, str]:
    """The newest live lane of each case."""
    rows = await session.execute(
        sa.select(PolicyEvaluation.case_id, PolicyEvaluation.lane)
        .where(PolicyEvaluation.mode == EvaluationMode.LIVE)
        .ext(distinct_on(PolicyEvaluation.case_id))
        .order_by(PolicyEvaluation.case_id, PolicyEvaluation.created_at.desc())
    )
    return {case_id: lane.value for case_id, lane in rows.all()}


async def _open_flags(session: AsyncSession) -> dict[uuid.UUID, int]:
    rows = await session.execute(
        sa.select(Flag.case_id, sa.func.count())
        .where(Flag.status == FlagStatus.OPEN)
        .group_by(Flag.case_id)
    )
    return {case_id: n for case_id, n in rows.all()}


async def staff_cases(session: AsyncSession) -> list[dict[str, Any]]:
    """Every case staff may see, newest activity first, with its lane and open flags."""
    cases = await session.scalars(
        sa.select(Case).where(staff_may_see()).order_by(Case.last_activity_at.desc())
    )
    lanes, flags = await _lanes(session), await _open_flags(session)
    referred = await _referred(session)
    return [
        {
            **_case(c),
            **({"status_label": "Referred"} if c.id in referred else {}),
            "lane": lanes.get(c.id),
            "open_flags": flags.get(c.id, 0),
        }
        for c in cases
    ]


async def _referred(session: AsyncSession) -> set[uuid.UUID]:
    """Files whose newest outcome is Refer: they wait for a second person. Staff only; the
    borrower still sees "With our team"."""
    rows = await session.execute(
        sa.select(ApplicationOutcome.case_id, ApplicationOutcome.outcome)
        .ext(distinct_on(ApplicationOutcome.case_id))
        .order_by(ApplicationOutcome.case_id, ApplicationOutcome.created_at.desc())
    )
    return {case_id for case_id, outcome in rows.all() if outcome == Outcome.REFER}


def _percent(value: Decimal) -> str:
    return f"{(value * 100).quantize(Decimal('0.01'))}%"


async def _portfolio(
    session: AsyncSession, case_ids: set[uuid.UUID], with_exception: int
) -> dict[str, Any]:
    """The debt ratio spread of personal loan files and the credit policy's portfolio limits.
    Every limit comes from the policy pack; one that is not confirmed shows as not available."""
    pack, today = get_pack(), datetime.now(UTC).date()
    rows = await session.execute(
        sa.select(PolicyEvaluation.case_id, PolicyEvaluation.figures)
        .where(PolicyEvaluation.mode == EvaluationMode.LIVE)
        .ext(distinct_on(PolicyEvaluation.case_id))
        .order_by(PolicyEvaluation.case_id, PolicyEvaluation.created_at.desc())
    )
    ratios = [
        Decimal(figure["value"])
        for case_id, figures in rows.all()
        if case_id in case_ids
        for figure in figures
        if figure["name"] == "debt_service_ratio"
    ]
    target = pack.value("dsr_target_max", today)
    exception = pack.value("dsr_exception_above", today)
    prohibited = pack.value("dsr_prohibited_above", today)
    spread: list[dict[str, Any]] = []
    high = None
    if target is not None and exception is not None and prohibited is not None:
        bands = (
            (f"Up to {_percent(target)}", lambda r: r <= target),
            (
                f"Above {_percent(target)} to {_percent(exception)}",
                lambda r: target < r <= exception,
            ),
            (
                f"Above {_percent(exception)} to {_percent(prohibited)}",
                lambda r: exception < r <= prohibited,
            ),
            (f"Above {_percent(prohibited)}", lambda r: r > prohibited),
        )
        spread = [{"band": label, "files": sum(map(inside, ratios))} for label, inside in bands]
        high = sum(r > exception for r in ratios)

    def share(label: str, count: int | None, total: int, key: str) -> dict[str, Any]:
        limit = pack.value(key, today)
        value = None if count is None or total == 0 else Decimal(count) / Decimal(total)
        return {
            "label": label,
            "value": None if value is None else _percent(value),
            "working": None if value is None else f"{count} of {total} files",
            "limit": None if limit is None else _percent(limit),
            "over": value is not None and limit is not None and value > limit,
        }

    return {
        "debt_ratio_spread": spread,
        "limits": [
            share(
                "Files with a reviewed exception",
                with_exception,
                len(case_ids),
                "portfolio_exception_share_max",
            ),
            share(
                "Files above the exception debt ratio",
                high,
                len(ratios),
                "portfolio_high_dsr_share_max",
            ),
        ],
    }


COPILOTS = (
    ("mortgage_underwriting", "Mortgage underwriting", "USD"),
    ("loss_mitigation", "Mortgage loss mitigation", "USD"),
    ("personal_loan", "Personal Banking: personal loans", "BBD"),
)
NEEDS_STAFF = ("open", "with_our_team", "draft")


def copilot_of(item: dict[str, Any]) -> str:
    if item["product"] == "personal_loan":
        return "personal_loan"
    return "loss_mitigation" if item["pillar"] == "loss_mitigation" else "mortgage_underwriting"


async def dashboard(session: AsyncSession) -> dict[str, Any]:
    """Counts and recent cases for both copilots. Amounts in USD and BBD are never added."""
    items = await staff_cases(session)
    now = datetime.now(UTC)
    cards = []
    for key, label, currency in COPILOTS:
        mine = [i for i in items if copilot_of(i) == key]
        by_status: dict[str, int] = {}
        for item in mine:
            by_status[item["status_label"]] = by_status.get(item["status_label"], 0) + 1
        waiting = [i for i in mine if i["status"] in NEEDS_STAFF]
        oldest = min(waiting, key=lambda i: i["last_activity_at"], default=None)
        cards.append(
            {
                "key": key,
                "label": label,
                "currency": currency,
                "total": len(mine),
                "needing_attention": len(waiting),
                "by_status": by_status,
                "oldest_waiting": None
                if oldest is None
                else {
                    "id": oldest["id"],
                    "case_ref": oldest["case_ref"],
                    "days": (now - datetime.fromisoformat(oldest["last_activity_at"])).days,
                },
            }
        )
    personal = [i for i in items if i["product"] == "personal_loan"]
    lanes: dict[str, int] = {}
    for item in personal:
        if item["lane"]:
            lanes[item["lane"]] = lanes.get(item["lane"], 0) + 1
    outcomes = await session.execute(
        sa.select(ApplicationOutcome.outcome, sa.func.count()).group_by(ApplicationOutcome.outcome)
    )
    with_exception = await session.scalar(
        sa.select(sa.func.count(sa.distinct(PolicyException.case_id))).where(
            PolicyException.status == ExceptionStatus.REVIEWED
        )
    )
    return {
        "cards": cards,
        "recent": items[:12],
        "personal_banking": {
            "lanes": lanes,
            "outcomes": {o.value: n for o, n in outcomes.all()},
            "files": len(personal),
            "files_with_a_reviewed_exception": with_exception or 0,
            "portfolio": await _portfolio(
                session, {uuid.UUID(i["id"]) for i in personal}, with_exception or 0
            ),
        },
    }
