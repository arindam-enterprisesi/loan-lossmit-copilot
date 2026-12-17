"""The policy lab: credit policy backtesting for personal loans (docs/policy-lab.md).

It never changes the live policy. A person applies an exported change by hand.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.policy_lab import copilot
from app.api.deps import get_current_user, get_storage, require_permission
from app.api.errors import ApiError
from app.db.enums import (
    Permission,
    PolicyAiUse,
    PolicyDatasetSource,
    PolicyProposalOrigin,
    PolicyWorkStatus,
)
from app.db.models import PolicyAiRun
from app.db.session import get_session
from app.llm.routing import routing_choice
from app.services.policy_lab import csv_data, documents, service
from app.services.policy_lab.settings import get_settings
from app.services.queue import POLICY_LAB_FUNCTION, JobQueue, get_queue
from app.services.security import CurrentUser
from app.storage import Storage

# Who may use the lab (config/auth.yaml). Whatever a role holds, a change is never reviewed by the
# person who wrote or submitted it.
VIEW = Permission.POLICY_VIEW
EDIT = Permission.POLICY_EDIT
REVIEW = Permission.POLICY_REVIEW

router = APIRouter(
    prefix="/lending/policy-lab",
    tags=["policy lab"],
    dependencies=[Depends(require_permission(VIEW))],
)
EDITS = [Depends(require_permission(EDIT))]
REVIEWS = [Depends(require_permission(REVIEW))]
Session = Annotated[AsyncSession, Depends(get_session)]
User = Annotated[CurrentUser, Depends(get_current_user)]
Queue = Annotated[JobQueue, Depends(get_queue)]
Files = Annotated[Storage, Depends(get_storage)]


class ChangeIn(BaseModel):
    parameter_id: str = Field(max_length=40)
    value: str = Field(max_length=20)


class ScenarioIn(BaseModel):
    name: str = Field(default="", max_length=80)
    changes: list[ChangeIn] = Field(max_length=20)


class BacktestIn(BaseModel):
    dataset_id: uuid.UUID
    scenarios: list[ScenarioIn]


class ProposalIn(BaseModel):
    title: str = Field(default="", max_length=200)
    changes: list[ChangeIn] = Field(max_length=20)
    rationale: str = Field(default="", max_length=4000)
    origin: Literal["manual", "advisor", "copilot"] = "manual"
    revises: uuid.UUID | None = None


class ProposalEdit(BaseModel):
    title: str = Field(max_length=200)
    changes: list[ChangeIn] = Field(max_length=20)
    rationale: str = Field(default="", max_length=4000)


class ReportIn(BaseModel):
    backtest_id: uuid.UUID


class ReviewIn(BaseModel):
    action: Literal["accept", "do_not_accept", "return"]
    note: str = Field(max_length=4000)
    acknowledged: list[str] = Field(default_factory=list, max_length=10)


class RuleReviewIn(BaseModel):
    action: Literal["confirm", "correct", "reject"]
    value: str | None = Field(default=None, max_length=20)
    rule_class: str | None = Field(default=None, max_length=30)
    note: str = Field(default="", max_length=1000)


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    dataset_id: uuid.UUID
    backtest_id: uuid.UUID | None = None
    earlier: list[Turn] = Field(default_factory=list, max_length=6)
    use_model_routing: bool | None = None  # unset: the server's setting


def _dump(changes: list[ChangeIn]) -> list[dict[str, Any]]:
    return [c.model_dump() for c in changes]


async def _start(
    session: AsyncSession,
    queue: JobQueue,
    user: CurrentUser,
    use: PolicyAiUse,
    subject_id: uuid.UUID,
    output: dict[str, Any] | None = None,
) -> PolicyAiRun:
    """Record the work, then queue it. Everything pending is committed first."""
    run = PolicyAiRun(
        use=use,
        status=PolicyWorkStatus.QUEUED,
        subject_id=subject_id,
        output=output or {},
        failures=[],
        created_by=uuid.UUID(user.id),
    )
    session.add(run)
    await session.commit()
    try:
        await queue.enqueue(POLICY_LAB_FUNCTION, str(run.id), job_id=f"policy-lab-{run.id}")
    except Exception as exc:
        run.status, run.error = PolicyWorkStatus.FAILED, "The job queue could not be reached."
        await session.commit()
        raise ApiError(503, "queue_unavailable", run.error) from exc
    return run


def _run_view(run: PolicyAiRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "status": run.status.value,
        "error": run.error,
        "at": run.created_at.isoformat() if run.created_at else None,
        "output": run.output if run.status == PolicyWorkStatus.DONE else None,
    }


# --- policy and datasets -------------------------------------------------------------------------


@router.get("/policy", operation_id="getPolicyLabPolicy")
async def policy(session: Session) -> dict[str, Any]:
    view = await service.policy_view(session)
    await session.commit()
    return view


@router.get("/datasets", operation_id="listPolicyDatasets")
async def list_datasets(session: Session) -> dict[str, Any]:
    return {"items": [service.dataset_view(d) for d in await service.datasets(session)]}


@router.get(
    "/datasets/template",
    operation_id="getPolicyDatasetTemplate",
    response_class=PlainTextResponse,
)
async def template() -> PlainTextResponse:
    return PlainTextResponse(csv_data.template(), media_type="text/csv")


@router.post("/datasets", operation_id="importPolicyDataset", dependencies=EDITS, status_code=201)
async def import_dataset(
    file: Annotated[UploadFile, File()],
    user: User,
    session: Session,
    name: Annotated[str, Form(max_length=200)] = "",
) -> dict[str, Any]:
    content = await file.read(get_settings().data.max_bytes + 1)
    row = await service.create_dataset(
        session, user, name or (file.filename or ""), PolicyDatasetSource.IMPORTED, content
    )
    await session.commit()
    return service.dataset_view(row, full=True)


@router.post(
    "/datasets/synthetic",
    operation_id="createSyntheticPolicyDataset",
    dependencies=EDITS,
    status_code=201,
)
async def synthetic_dataset(user: User, session: Session) -> dict[str, Any]:
    row = await service.create_synthetic(session, user)
    await session.commit()
    return service.dataset_view(row, full=True)


@router.get("/datasets/{dataset_id}", operation_id="getPolicyDataset")
async def get_dataset(dataset_id: uuid.UUID, session: Session) -> dict[str, Any]:
    return service.dataset_view(await service.dataset(session, dataset_id), full=True)


@router.get("/datasets/{dataset_id}/analysis", operation_id="getPolicyAnalysis")
async def get_analysis(dataset_id: uuid.UUID, session: Session) -> dict[str, Any]:
    result = await service.analysis_of(session, dataset_id)
    latest = await session.scalar(
        sa.select(PolicyAiRun)
        .where(PolicyAiRun.use == PolicyAiUse.ADVISOR, PolicyAiRun.subject_id == dataset_id)
        .order_by(PolicyAiRun.created_at.desc())
        .limit(1)
    )
    result["latest_suggestions"] = None if latest is None else _run_view(latest)
    await session.commit()
    return result


@router.post(
    "/datasets/{dataset_id}/suggestions",
    operation_id="requestPolicySuggestions",
    dependencies=EDITS,
    status_code=202,
)
async def request_suggestions(
    dataset_id: uuid.UUID, user: User, session: Session, queue: Queue
) -> dict[str, Any]:
    await service.ready_dataset(session, dataset_id)
    run = await _start(session, queue, user, PolicyAiUse.ADVISOR, dataset_id)
    await session.refresh(run)
    return _run_view(run)


@router.get("/suggestions/{run_id}", operation_id="getPolicySuggestions")
async def get_suggestions(run_id: uuid.UUID, session: Session) -> dict[str, Any]:
    run = await session.get(PolicyAiRun, run_id)
    if run is None or run.use != PolicyAiUse.ADVISOR:
        raise ApiError(404, "not_found", "Suggestions not found")
    return _run_view(run)


# --- backtests -----------------------------------------------------------------------------------


@router.post("/backtests", operation_id="runPolicyBacktest", dependencies=EDITS, status_code=201)
async def run_backtest(body: BacktestIn, user: User, session: Session) -> dict[str, Any]:
    row = await service.create_backtest(
        session,
        user,
        body.dataset_id,
        [{"name": s.name, "changes": _dump(s.changes)} for s in body.scenarios],
    )
    await session.commit()
    return await service.backtest_view(session, row)


@router.get("/backtests", operation_id="listPolicyBacktests")
async def list_backtests(session: Session) -> dict[str, Any]:
    return {"items": await service.backtests(session)}


@router.get("/backtests/{backtest_id}", operation_id="getPolicyBacktest")
async def get_backtest(backtest_id: uuid.UUID, session: Session) -> dict[str, Any]:
    return await service.backtest_view(session, await service.backtest(session, backtest_id))


@router.get("/backtests/{backtest_id}/applications", operation_id="listPolicyBacktestApplications")
async def list_applications(
    backtest_id: uuid.UUID,
    session: Session,
    scenario: int = 0,
    show: Literal["all", "changed", "newly_within", "no_longer_within"] = "changed",
    group: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    return await service.backtest_applications(
        session, backtest_id, scenario=scenario, show=show, group=group, limit=limit, offset=offset
    )


@router.get(
    "/backtests/{backtest_id}/applications/{row_id}",
    operation_id="getPolicyBacktestApplication",
)
async def get_application(
    backtest_id: uuid.UUID, row_id: uuid.UUID, session: Session, scenario: int = 0
) -> dict[str, Any]:
    return await service.backtest_application(session, backtest_id, row_id, scenario=scenario)


# --- proposed changes ----------------------------------------------------------------------------


@router.get("/proposals", operation_id="listPolicyProposals")
async def list_proposals(session: Session) -> dict[str, Any]:
    return {"items": await service.proposals(session)}


@router.post("/proposals", operation_id="createPolicyProposal", dependencies=EDITS, status_code=201)
async def create_proposal(body: ProposalIn, user: User, session: Session) -> dict[str, Any]:
    row = await service.create_proposal(
        session,
        user,
        title=body.title,
        changes=_dump(body.changes),
        rationale=body.rationale,
        origin=PolicyProposalOrigin(body.origin),
        revises_id=body.revises,
    )
    view = await service.proposal_view(session, user, row)
    await session.commit()
    return view


@router.get("/proposals/{proposal_id}", operation_id="getPolicyProposal")
async def get_proposal(proposal_id: uuid.UUID, user: User, session: Session) -> dict[str, Any]:
    row = await service.proposal(session, proposal_id)
    return await service.proposal_view(session, user, row)


@router.put("/proposals/{proposal_id}", operation_id="updatePolicyProposal", dependencies=EDITS)
async def update_proposal(
    proposal_id: uuid.UUID, body: ProposalEdit, user: User, session: Session
) -> dict[str, Any]:
    row = await service.update_proposal(
        session,
        user,
        proposal_id,
        title=body.title,
        changes=_dump(body.changes),
        rationale=body.rationale,
    )
    view = await service.proposal_view(session, user, row)
    await session.commit()
    return view


@router.post(
    "/proposals/{proposal_id}/report", operation_id="reportPolicyProposal", dependencies=EDITS
)
async def make_report(
    proposal_id: uuid.UUID, body: ReportIn, user: User, session: Session, queue: Queue
) -> dict[str, Any]:
    row, version = await service.add_report(session, user, proposal_id, body.backtest_id)
    service.set_narrative(row, version, {"status": "queued"})
    try:
        await _start(session, queue, user, PolicyAiUse.REPORT, row.id, {"version": version})
    except ApiError:
        service.set_narrative(row, version, {"status": "not_available"})
        await session.commit()
    await session.refresh(row)
    return await service.proposal_view(session, user, row)


@router.post(
    "/proposals/{proposal_id}/submit", operation_id="submitPolicyProposal", dependencies=EDITS
)
async def submit(proposal_id: uuid.UUID, user: User, session: Session) -> dict[str, Any]:
    row = await service.submit_proposal(session, user, proposal_id)
    view = await service.proposal_view(session, user, row)
    await session.commit()
    return view


@router.post(
    "/proposals/{proposal_id}/review", operation_id="reviewPolicyProposal", dependencies=REVIEWS
)
async def review(
    proposal_id: uuid.UUID, body: ReviewIn, user: User, session: Session
) -> dict[str, Any]:
    row = await service.review_proposal(
        session,
        user,
        proposal_id,
        action=body.action,
        note=body.note,
        acknowledged=body.acknowledged,
    )
    view = await service.proposal_view(session, user, row)
    await session.commit()
    return view


@router.get("/proposals/{proposal_id}/export", operation_id="exportPolicyProposal")
async def export_proposal(proposal_id: uuid.UUID, user: User, session: Session) -> dict[str, Any]:
    result = await service.export_proposal(session, user, proposal_id)
    await session.commit()
    return result


# --- policy documents ----------------------------------------------------------------------------


@router.get("/documents", operation_id="listPolicyDocuments")
async def list_documents(session: Session) -> dict[str, Any]:
    return {"items": [documents.view(d, full=False) for d in await documents.documents(session)]}


@router.post("/documents", operation_id="uploadPolicyDocument", dependencies=EDITS, status_code=201)
async def upload_document(
    file: Annotated[UploadFile, File()],
    user: User,
    session: Session,
    storage: Files,
    queue: Queue,
) -> dict[str, Any]:
    data = await file.read(documents.MAX_BYTES + 1)
    row, new = await documents.create(session, user, file.filename or "", data, storage)
    if new:
        await _start(session, queue, user, PolicyAiUse.EXTRACTION, row.id)
        await session.refresh(row)
    return documents.view(row)


@router.get("/documents/{document_id}", operation_id="getPolicyDocument")
async def get_document(document_id: uuid.UUID, session: Session) -> dict[str, Any]:
    return documents.view(await documents.document(session, document_id))


@router.post(
    "/documents/{document_id}/rules/{rule_id}/review",
    operation_id="reviewPolicyDocumentRule",
    dependencies=EDITS,
)
async def review_rule(
    document_id: uuid.UUID, rule_id: str, body: RuleReviewIn, user: User, session: Session
) -> dict[str, Any]:
    row = await documents.review_rule(
        session,
        user,
        document_id,
        rule_id,
        action=body.action,
        value=body.value,
        rule_class=body.rule_class,
        note=body.note,
    )
    view = documents.view(row)
    await session.commit()
    return view


@router.post(
    "/documents/{document_id}/challenger",
    operation_id="makePolicyDocumentChallenger",
    dependencies=EDITS,
    status_code=201,
)
async def document_challenger(
    document_id: uuid.UUID, user: User, session: Session
) -> dict[str, Any]:
    row, locked = await documents.make_challenger(session, user, document_id)
    view = await service.proposal_view(session, user, row)
    await session.commit()
    return {"proposal": view, "locked": locked}


# --- the chat ------------------------------------------------------------------------------------


@router.post("/chat", operation_id="askPolicyLab")
async def ask(body: Question, session: Session) -> dict[str, Any]:
    """Not stored: the screen sends the last few turns back with each question."""
    await service.ready_dataset(session, body.dataset_id)
    earlier = "\n".join(f"{t.role}: {t.content}" for t in body.earlier)
    with routing_choice(body.use_model_routing):
        answer = await copilot.ask(
            session, body.question.strip(), earlier, body.dataset_id, body.backtest_id
        )
    await session.commit()
    return {
        "answer": answer.text,
        "citations": answer.citations,
        "looked_up": [tool for tool, _, _ in answer.calls],
    }
