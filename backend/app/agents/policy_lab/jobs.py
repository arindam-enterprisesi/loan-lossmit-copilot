"""The policy lab's background work: search and advice, report narrative, document reading.

The status lives on the AI run record and the screen polls it. If the model is off or fails, the
computed figures stand and the words say "not available".
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.policy_lab import steps
from app.agents.scores import from_reasons
from app.db.enums import PolicyAiUse, PolicyWorkStatus
from app.db.models import PolicyAiRun, PolicyDocument, PolicyProposal
from app.llm import tracing
from app.llm.gateway import Gateway, get_gateway
from app.services.credit_policy import get_pack
from app.services.policy_lab import analysis, documents, engine, optimiser, service
from app.settings import get_settings

logger = logging.getLogger(__name__)

NO_MODEL = "The model is switched off in this setup."
MODEL_FAILED = "The model could not be reached."


def _gateway(given: Gateway | None) -> Gateway | None:
    if given is not None:
        return given
    return None if get_settings().pipeline_llm == "fake" else get_gateway()


async def _advisor(session: AsyncSession, run: PolicyAiRun, gateway: Gateway | None) -> None:
    pack = await service.remember_champion(session)
    _, records = await service.load_records(session, run.subject_id)
    refused = await service.not_accepted(session)
    notes = await service.reviewer_notes(session)

    def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
        comparison = engine.Comparison(pack, records)
        findings = analysis.analyse(comparison, service.today())["findings"]
        return optimiser.search(comparison, service.today(), refused), findings

    search, findings = await asyncio.to_thread(work)
    output: dict[str, Any] = {"champion_hash": pack.content_hash, "search": search}
    usage = steps.Usage()
    if gateway is None:
        output["advice_unavailable"] = NO_MODEL
    else:
        try:
            output["advice"] = await steps.advise(findings, search, notes, gateway, usage)
        except Exception as exc:  # the tested candidates stand without the words
            logger.warning("policy advisor failed: %s", type(exc).__name__)
            output["advice_unavailable"] = MODEL_FAILED
    _finish(run, usage, output)


async def _report(session: AsyncSession, run: PolicyAiRun, gateway: Gateway | None) -> None:
    proposal = await session.get(PolicyProposal, run.subject_id)
    version = int(run.output["version"])
    if proposal is None:
        raise LookupError("proposal")
    content = next(r["content"] for r in proposal.reports if r["version"] == version)
    usage = steps.Usage()
    narrative: dict[str, Any] = {"status": "not_available", "reason": NO_MODEL}
    if gateway is not None:
        try:
            narrative = await steps.write_narrative(content, gateway, usage)
        except Exception as exc:
            logger.warning("policy report writer failed: %s", type(exc).__name__)
            narrative = {"status": "not_available", "reason": MODEL_FAILED}
    service.set_narrative(proposal, version, narrative)
    _finish(run, usage, {"version": version, "narrative": narrative["status"]})


async def _extraction(session: AsyncSession, run: PolicyAiRun, gateway: Gateway | None) -> None:
    document = await session.get(PolicyDocument, run.subject_id)
    if document is None:
        raise LookupError("document")
    usage = steps.Usage()
    error = NO_MODEL if gateway is None else None
    if gateway is not None:
        pack, on = get_pack(), service.today()
        try:
            statements = await steps.read_policy(
                document.lines, documents.executable_keys(pack, on), gateway, usage
            )
            document.rules = documents.compare(statements, pack, on)
            document.status = PolicyWorkStatus.DONE
            document.error = None
        except Exception as exc:
            logger.warning("policy reader failed: %s", type(exc).__name__)
            error = MODEL_FAILED
    if error:
        document.status, document.error = PolicyWorkStatus.FAILED, error
    _finish(run, usage, {"rules": len((document.rules or {}).get("rules", []))}, error)


def _finish(
    run: PolicyAiRun, usage: steps.Usage, output: dict[str, Any], error: str | None = None
) -> None:
    run.status = PolicyWorkStatus.FAILED if error else PolicyWorkStatus.DONE
    run.model, run.prompt_id = usage.model, usage.prompt_id
    run.input_tokens, run.output_tokens = usage.input_tokens, usage.output_tokens
    run.failures = usage.failures
    run.output, run.error = output, error


def _scores(run: PolicyAiRun, gateway: Gateway | None) -> dict[str, int]:
    """What the checks removed, and whether a model step did not complete. With the model
    switched off nothing was tried, so nothing failed."""
    failed = gateway is not None and (
        run.status == PolicyWorkStatus.FAILED
        or "advice_unavailable" in run.output
        or run.output.get("narrative") == "not_available"
    )
    return from_reasons(run.failures, failed=failed)


async def run_policy_lab_job(
    factory: async_sessionmaker[AsyncSession], run_id: uuid.UUID, *, gateway: Gateway | None = None
) -> None:
    async with factory() as session:
        run = await session.get(PolicyAiRun, run_id)
        if run is None or run.status == PolicyWorkStatus.DONE:
            return
        run.status = PolicyWorkStatus.RUNNING
        await session.commit()
        try:
            handler = {
                PolicyAiUse.ADVISOR: _advisor,
                PolicyAiUse.REPORT: _report,
                PolicyAiUse.EXTRACTION: _extraction,
            }[run.use]
            model = _gateway(gateway)
            with tracing.work_span(
                f"work.policy_{run.use.value}", metadata={"run_id": str(run_id)}
            ) as work:
                try:
                    await handler(session, run, model)
                    work.score(_scores(run, model))
                    await session.commit()
                except Exception:
                    work.score(from_reasons([], failed=True))
                    raise
        except Exception as exc:
            logger.exception("policy lab job %s failed: %s", run_id, type(exc).__name__)
            await session.rollback()
            failed = await session.get(PolicyAiRun, run_id)
            if failed is not None:
                failed.status = PolicyWorkStatus.FAILED
                failed.error = "The work could not be finished. Try again."
                await session.commit()
