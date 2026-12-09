"""The policy lab's records. It writes only to the lab's own tables and the audit log."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError
from app.db.enums import (
    PolicyDatasetSource,
    PolicyDatasetStatus,
    PolicyProposalOrigin,
    PolicyProposalState,
)
from app.db.models import (
    AuditEvent,
    PolicyBacktest,
    PolicyDataset,
    PolicyDatasetRow,
    PolicyProposal,
    PolicyVersion,
    User,
)
from app.services import audit
from app.services import personal_loan as pl
from app.services.credit_policy import (
    Parameter,
    PolicyPack,
    get_pack,
    library,
    passages_for,
)
from app.services.policy_lab import (
    analysis,
    csv_data,
    engine,
    export,
    optimiser,
    report,
    synthetic,
    variants,
)
from app.services.policy_lab.records import Record
from app.services.policy_lab.settings import get_settings
from app.services.security import CurrentUser

CLAUSES = {
    "R-AGE": "BB-02",
    "R-AMOUNT-MIN": "BB-03",
    "R-AMOUNT-MAX": "BB-03",
    "R-TERM-MIN": "BB-04",
    "R-TERM-MAX": "v0.9 s9.3",
    "R-DSR": "v0.9 s8, s9.3, App A",
    "R-STRESS": "v0.9 s8",
    "R-RESIDUAL": "v0.9 s8, BB-07, BB-08",
    "R-EXPOSURE": "v0.9 s9.3",
    "R-SCORE": "BB-17",
    "R-ARREARS": "BB-18",
    "R-TENURE": "BB-15",
    "R-RETIREMENT": "v0.9 s6.2",
    "R-DOC-PAYSLIP": "BB-23",
    "R-DOC-ADDRESS": "BB-24",
    "R-DOC-LETTER": "BB-25",
    "R-DOC-STATEMENT": "BB-26",
}
# Code rules with no value to change. A challenger cannot switch any of them off.
FIXED_CONTROLS = (
    ("G-IDENTITY", "Identity check"),
    ("G-FRAUD", "Fraud check"),
    ("R-SANCTIONS", "Sanctions and AML screening"),
    ("R-EMPLOYER", "Employer verification"),
    ("R-EXISTING", "Existing borrowing with the bank"),
    ("G-NOT-RECORDED", "Any of these five not recorded means Cannot check"),
    ("R-ID-EXPIRY", "Identity document is in date"),
    ("R-MISSING", "Missing information"),
    ("v0.9 s6.2", "Enhanced review triggers"),
)
LIST_LIMIT = 50


def today() -> date:
    return datetime.now(UTC).date()


def method() -> str:
    """How figures are worked out. A result made another way is out of date."""
    return get_settings().version


def stale(run: PolicyBacktest) -> bool:
    return run.champion_hash != get_pack().content_hash or run.summary.get("method") != method()


def code_of(proposal: PolicyProposal) -> str:
    return f"CP-{proposal.number:04d}"


async def _audit(
    session: AsyncSession,
    user: CurrentUser,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=before,
        after=after,
        reason=reason,
    )


# --- the policy ----------------------------------------------------------------------------------


async def remember_champion(session: AsyncSession) -> PolicyPack:
    """Every champion the lab sees is saved whole, so versions compare after files change."""
    pack = get_pack()
    known = await session.scalar(
        sa.select(PolicyVersion.id).where(PolicyVersion.content_hash == pack.content_hash).limit(1)
    )
    if known is None:
        session.add(
            PolicyVersion(
                content_hash=pack.content_hash,
                version=pack.version,
                parameters=[p.model_dump(mode="json") for p in pack.parameters],
            )
        )
        await session.flush()
    return pack


async def pack_of(session: AsyncSession, content_hash: str) -> PolicyPack:
    if content_hash == get_pack().content_hash:
        return get_pack()
    row = await session.scalar(
        sa.select(PolicyVersion).where(PolicyVersion.content_hash == content_hash).limit(1)
    )
    if row is None:
        raise ApiError(409, "policy_version_missing", "That policy version is not stored.")
    return PolicyPack(
        version=row.version,
        content_hash=row.content_hash,
        parameters=tuple(Parameter.model_validate(p) for p in row.parameters),
    )


async def policy_view(session: AsyncSession) -> dict[str, Any]:
    pack = await remember_champion(session)
    settings, on = get_settings(), today()
    entries = library(on)
    rule_of = {key: rule for rule, (_, keys) in analysis.RULES.items() for key in keys}
    parameters = []
    for p in pack.parameters:
        if p.effective_to is not None and on > p.effective_to:
            continue
        parameters.append(
            {
                "id": p.id,
                "key": p.key,
                "value": p.value,
                "shown": variants.value_shown(p.value, p.unit),
                "unit": p.unit,
                "source": p.source,
                "basis": p.basis,
                "status": p.status,
                "meaning": " ".join(entries.get(p.id, {}).get("lines", [])),
                "class": settings.class_of(p.key),
                "changeable": settings.changeable(p.key)
                and p.status == "confirmed"
                and p.value is not None,
                "regional": p.id.startswith("POL-"),
                "reprices": p.key in settings.reprices,
                "used": p.key not in settings.unused,
                "rule_id": rule_of.get(p.key),
                "lab_limits": None
                if (bounds := settings.bounds.get(p.key)) is None
                else {
                    "min": variants.value_shown(f"{bounds.min:f}", p.unit),
                    "max": variants.value_shown(f"{bounds.max:f}", p.unit),
                },
            }
        )
    versions = list(
        await session.scalars(sa.select(PolicyVersion).order_by(PolicyVersion.created_at.desc()))
    )
    history = []
    for newer, older in zip(versions, [*versions[1:], None], strict=True):
        old = {p["id"]: p["value"] for p in older.parameters} if older else {}
        history.append(
            {
                "version": newer.version,
                "first_seen": newer.created_at.isoformat(),
                "current": newer.content_hash == pack.content_hash,
                "changes": [
                    {"parameter_id": p["id"], "from": old.get(p["id"]), "to": p["value"]}
                    for p in newer.parameters
                    if older is not None and old.get(p["id"]) != p["value"]
                ],
            }
        )
    empty = engine.Comparison(pack, [], settings)
    return {
        "version": pack.version,
        "label": "illustrative",
        "lab_settings_version": settings.version,
        "parameters": parameters,
        "rules": [
            {"rule_id": rule, "title": analysis.title(rule), "passages": passages_for(clause)}
            for rule, clause in CLAUSES.items()
        ],
        "fixed_controls": [{"id": i, "title": t} for i, t in FIXED_CONTROLS],
        "history": history,
        "consistency": analysis.consistency(empty, on),
    }


# --- datasets ------------------------------------------------------------------------------------


def dataset_view(row: PolicyDataset, *, full: bool = False) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": str(row.id),
        "name": row.name,
        "source": row.source.value,
        "status": row.status.value,
        "row_count": row.row_count,
        "excluded_count": row.excluded_count,
        "at": row.created_at.isoformat(),
        "note": engine.SYNTHETIC_NOTE if row.source == PolicyDatasetSource.SYNTHETIC else None,
    }
    if full:
        view["quality"] = row.quality
    return view


async def create_dataset(
    session: AsyncSession,
    user: CurrentUser,
    name: str,
    source: PolicyDatasetSource,
    content: bytes,
) -> PolicyDataset:
    try:
        read = await asyncio.to_thread(csv_data.read_csv, content, get_pack())
    except csv_data.FileRefused as exc:
        raise ApiError(422, "file_refused", str(exc)) from exc
    dataset = PolicyDataset(
        name=name.strip()[:200] or "Imported applications",
        source=source,
        status=PolicyDatasetStatus.BLOCKED if read["blocked"] else PolicyDatasetStatus.READY,
        quality=read["quality"],
        row_count=read["quality"]["rows"],
        excluded_count=read["quality"]["excluded"],
        created_by=uuid.UUID(user.id),
    )
    session.add(dataset)
    await session.flush()
    await session.execute(
        sa.insert(PolicyDatasetRow),
        [
            {
                "dataset_id": dataset.id,
                "reference": row["reference"],
                "application_date": row["application_date"],
                "data": row["record"].to_json() if row["record"] else {},
                "issues": row["issues"],
                "excluded": row["excluded"],
            }
            for row in read["rows"]
        ],
    )
    await _audit(
        session,
        user,
        "policy_dataset.created",
        "policy_dataset",
        dataset.id,
        after={
            "source": source.value,
            "rows": dataset.row_count,
            "left_out": dataset.excluded_count,
        },
    )
    await session.refresh(dataset)
    return dataset


async def create_synthetic(session: AsyncSession, user: CurrentUser) -> PolicyDataset:
    text = await asyncio.to_thread(synthetic.generate, get_pack())
    config = get_settings().synthetic
    return await create_dataset(
        session,
        user,
        f"Synthetic applications {config.first_date:%b %Y} to {config.last_date:%b %Y}",
        PolicyDatasetSource.SYNTHETIC,
        text.encode(),
    )


async def datasets(session: AsyncSession) -> list[PolicyDataset]:
    rows = await session.scalars(
        sa.select(PolicyDataset).order_by(PolicyDataset.created_at.desc()).limit(LIST_LIMIT)
    )
    return list(rows)


async def dataset(session: AsyncSession, dataset_id: uuid.UUID) -> PolicyDataset:
    row = await session.get(PolicyDataset, dataset_id)
    if row is None:
        raise ApiError(404, "not_found", "Dataset not found")
    return row


async def ready_dataset(session: AsyncSession, dataset_id: uuid.UUID) -> PolicyDataset:
    row = await dataset(session, dataset_id)
    if row.status != PolicyDatasetStatus.READY:
        raise ApiError(
            409,
            "dataset_blocked",
            "Too many rows were left out of this dataset to test it. See its quality report.",
        )
    return row


async def load_records(
    session: AsyncSession, dataset_id: uuid.UUID
) -> tuple[list[uuid.UUID], list[Record]]:
    rows = await session.execute(
        sa.select(PolicyDatasetRow.id, PolicyDatasetRow.data)
        .where(PolicyDatasetRow.dataset_id == dataset_id, ~PolicyDatasetRow.excluded)
        .order_by(PolicyDatasetRow.reference)
    )
    found = rows.all()
    return [r.id for r in found], [Record.from_json(r.data) for r in found]


async def analysis_of(session: AsyncSession, dataset_id: uuid.UUID) -> dict[str, Any]:
    row = await ready_dataset(session, dataset_id)
    pack = await remember_champion(session)
    _, records = await load_records(session, dataset_id)

    def work() -> dict[str, Any]:
        comparison = engine.Comparison(pack, records)
        return {
            "champion": comparison.champion_summary(),
            **analysis.analyse(comparison, today()),
        }

    result = await asyncio.to_thread(work)
    return {"dataset": dataset_view(row), "champion_version": pack.version, **result}


# --- backtests -----------------------------------------------------------------------------------


def parse_scenarios(
    pack: PolicyPack, scenarios: Sequence[dict[str, Any]]
) -> list[tuple[str, tuple[variants.Change, ...], PolicyPack]]:
    settings = get_settings()
    if not 1 <= len(scenarios) <= settings.backtest.max_challengers:
        raise ApiError(
            422,
            "scenario_count",
            f"Test from 1 to {settings.backtest.max_challengers} challengers at a time.",
        )
    parsed = []
    for number, scenario in enumerate(scenarios, start=1):
        try:
            changes = variants.parse_changes(scenario.get("changes") or [])
            variant = variants.apply_changes(pack, changes, today())
        except variants.ChangeError as exc:
            raise ApiError(422, "change_refused", str(exc)) from exc
        name = str(scenario.get("name") or f"Challenger {number}")[:80]
        parsed.append((name, changes, variant))
    return parsed


async def create_backtest(
    session: AsyncSession,
    user: CurrentUser,
    dataset_id: uuid.UUID,
    scenarios: Sequence[dict[str, Any]],
) -> PolicyBacktest:
    await ready_dataset(session, dataset_id)
    pack = await remember_champion(session)
    parsed = parse_scenarios(pack, scenarios)
    _, records = await load_records(session, dataset_id)

    def work() -> tuple[dict[str, Any], dict[str, Any]]:
        comparison = engine.Comparison(pack, records)
        summary: dict[str, Any] = {
            "method": method(),
            "champion": comparison.champion_summary(),
            "scenarios": [],
        }
        groups: dict[str, Any] = {"champion": [r.group for r in comparison.rows], "scenarios": []}
        for name, changes, variant in parsed:
            rows, result = comparison.challenge(variant)
            summary["scenarios"].append(
                {
                    "name": name,
                    "version": variant.version,
                    "signature": optimiser.signature(changes),
                    "changes": variants.describe(pack, changes),
                    "result": result,
                }
            )
            groups["scenarios"].append([r.group for r in rows])
        return summary, groups

    summary, groups = await asyncio.to_thread(work)
    backtest = PolicyBacktest(
        dataset_id=dataset_id,
        champion_hash=pack.content_hash,
        scenarios=[
            {"name": name, "changes": [c.to_json() for c in changes]} for name, changes, _ in parsed
        ],
        summary=summary,
        groups=groups,
        created_by=uuid.UUID(user.id),
    )
    session.add(backtest)
    await session.flush()
    await _audit(
        session,
        user,
        "policy_backtest.run",
        "policy_backtest",
        backtest.id,
        after={"dataset_id": str(dataset_id), "scenarios": backtest.scenarios},
    )
    await session.refresh(backtest)
    return backtest


async def backtest(session: AsyncSession, backtest_id: uuid.UUID) -> PolicyBacktest:
    row = await session.get(PolicyBacktest, backtest_id)
    if row is None:
        raise ApiError(404, "not_found", "Backtest not found")
    return row


async def backtest_view(session: AsyncSession, row: PolicyBacktest) -> dict[str, Any]:
    data = await dataset(session, row.dataset_id)
    champion = row.summary["champion"]
    return {
        "id": str(row.id),
        "dataset": dataset_view(data),
        "at": row.created_at.isoformat(),
        "out_of_date": stale(row),
        "note": engine.LIMITS_NOTE,
        "champion": champion,
        "scenarios": [
            {
                **scenario,
                "metrics": report.metric_rows(champion, scenario["result"]),
                "rules": report.rule_rows(champion, scenario["result"]),
            }
            for scenario in row.summary["scenarios"]
        ],
    }


async def backtests(session: AsyncSession) -> list[dict[str, Any]]:
    rows = await session.execute(
        sa.select(PolicyBacktest, PolicyDataset.name)
        .join(PolicyDataset, PolicyDataset.id == PolicyBacktest.dataset_id)
        .order_by(PolicyBacktest.created_at.desc())
        .limit(LIST_LIMIT)
    )
    return [
        {
            "id": str(run.id),
            "dataset_name": name,
            "at": run.created_at.isoformat(),
            "out_of_date": stale(run),
            "scenarios": [s["name"] for s in run.scenarios],
        }
        for run, name in rows.all()
    ]


def _check_scenario(run: PolicyBacktest, scenario: int) -> None:
    if not 0 <= scenario < len(run.scenarios):
        raise ApiError(404, "not_found", "That challenger is not in this backtest")


async def backtest_applications(
    session: AsyncSession,
    backtest_id: uuid.UUID,
    *,
    scenario: int = 0,
    show: str = "changed",
    group: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    run = await backtest(session, backtest_id)
    _check_scenario(run, scenario)
    ids, records = await load_records(session, run.dataset_id)
    today_groups, after_groups = run.groups["champion"], run.groups["scenarios"][scenario]
    within = engine.WITHIN_GROUPS
    found = []
    for row_id, record, before, after in zip(ids, records, today_groups, after_groups, strict=True):
        keep = {
            "all": True,
            "changed": before != after,
            "newly_within": after in within and before not in within,
            "no_longer_within": before in within and after not in within,
        }.get(show, before != after)
        if keep and (group is None or after == group):
            found.append(
                {
                    "row_id": str(row_id),
                    "reference": record.reference,
                    "application_date": record.inputs.reference_date.isoformat(),
                    "amount": str(record.inputs.amount),
                    "term_months": record.inputs.term_months,
                    "today": before,
                    "proposed": after,
                    "recorded_outcome": record.outcome,
                }
            )
    return {"total": len(found), "items": found[offset : offset + limit]}


async def backtest_application(
    session: AsyncSession, backtest_id: uuid.UUID, row_id: uuid.UUID, *, scenario: int = 0
) -> dict[str, Any]:
    run = await backtest(session, backtest_id)
    _check_scenario(run, scenario)
    row = await session.get(PolicyDatasetRow, row_id)
    if row is None or row.dataset_id != run.dataset_id or row.excluded:
        raise ApiError(404, "not_found", "Application not found")
    record = Record.from_json(row.data)
    champion = await pack_of(session, run.champion_hash)
    changes = variants.parse_changes(run.scenarios[scenario]["changes"])
    variant = variants.apply_changes(champion, changes, record.inputs.reference_date)

    def side(pack: PolicyPack) -> dict[str, Any]:
        result = pl.evaluate(pack, record.inputs)
        assessed = engine.assess(pack, record)
        return {
            "group": assessed.group,
            "results": [r.to_json() for r in result.results],
            "figures": [
                {**f.to_json(), "shown": engine.shown(str(f.value), f.unit)} for f in result.figures
            ],
            "grade": result.grade,
        }

    return {
        "reference": record.reference,
        "application": record.inputs.to_json(),
        "checks": {
            "identity": record.identity_check,
            "fraud": record.fraud_check,
            **dict(record.inputs.checks),
        },
        "gates": [{"id": g, "title": engine.GATE_TITLES[g]} for g in engine.gate(record)],
        "recorded_outcome": record.outcome,
        "booked_terms": {
            "amount": None if record.booked_amount is None else str(record.booked_amount),
            "term_months": record.booked_term_months,
            "differs": engine.lent_differently(record),
        }
        if record.booked
        else None,
        "repayment": {
            "booked": record.booked,
            "months_on_book": record.months_on_book,
            "worst_days_past_due_12m": record.worst_days_past_due_12m,
            "loss_amount": None if record.loss_amount is None else str(record.loss_amount),
        },
        "today": side(champion),
        "proposed": side(variant),
    }


# --- proposed changes ----------------------------------------------------------------------------


async def _names(session: AsyncSession, ids: Sequence[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = [i for i in ids if i is not None]
    if not wanted:
        return {}
    rows = await session.execute(sa.select(User.id, User.name).where(User.id.in_(wanted)))
    return {row.id: row.name for row in rows}


def _changes_of(items: Sequence[dict[str, Any]]) -> tuple[variants.Change, ...]:
    try:
        return variants.parse_changes(items)
    except variants.ChangeError as exc:
        raise ApiError(422, "change_refused", str(exc)) from exc


def _checked(pack: PolicyPack, items: Sequence[dict[str, Any]]) -> list[dict[str, str]]:
    changes = _changes_of(items)
    try:
        variants.apply_changes(pack, changes, today())
    except variants.ChangeError as exc:
        raise ApiError(422, "change_refused", str(exc)) from exc
    return [c.to_json() for c in changes]


async def create_proposal(
    session: AsyncSession,
    user: CurrentUser,
    *,
    title: str,
    changes: Sequence[dict[str, Any]],
    origin: PolicyProposalOrigin = PolicyProposalOrigin.MANUAL,
    rationale: str = "",
    revises_id: uuid.UUID | None = None,
) -> PolicyProposal:
    pack = await remember_champion(session)
    if revises_id is not None:
        await proposal(session, revises_id)
    row = PolicyProposal(
        title=title.strip()[:200] or "Proposed change",
        state=PolicyProposalState.DRAFT,
        origin=origin,
        changes=_checked(pack, changes),
        base_hash=pack.content_hash,
        rationale=rationale.strip(),
        revises_id=revises_id,
        reports=[],
        created_by=uuid.UUID(user.id),
    )
    session.add(row)
    await session.flush()
    await session.refresh(row)
    await _audit(
        session,
        user,
        "policy_proposal.created",
        "policy_proposal",
        row.id,
        after={"changes": row.changes, "origin": origin.value},
    )
    return row


async def proposal(session: AsyncSession, proposal_id: uuid.UUID) -> PolicyProposal:
    row = await session.get(PolicyProposal, proposal_id)
    if row is None:
        raise ApiError(404, "not_found", "Proposed change not found")
    return row


def _draft_only(row: PolicyProposal) -> None:
    if row.state != PolicyProposalState.DRAFT:
        raise ApiError(409, "not_a_draft", "Only a draft can be edited. Make a revision instead.")


async def update_proposal(
    session: AsyncSession,
    user: CurrentUser,
    proposal_id: uuid.UUID,
    *,
    title: str,
    changes: Sequence[dict[str, Any]],
    rationale: str,
) -> PolicyProposal:
    row = await proposal(session, proposal_id)
    _draft_only(row)
    pack = await remember_champion(session)
    before = {"changes": row.changes, "title": row.title}
    row.title = title.strip()[:200] or row.title
    row.rationale = rationale.strip()
    row.changes = _checked(pack, changes)
    row.base_hash = pack.content_hash
    await _audit(
        session,
        user,
        "policy_proposal.updated",
        "policy_proposal",
        row.id,
        before=before,
        after={"changes": row.changes, "title": row.title},
    )
    return row


def _current_report(row: PolicyProposal) -> dict[str, Any] | None:
    """The newest report, only if it still matches the values and today's policy."""
    if not row.reports:
        return None
    latest: dict[str, Any] = row.reports[-1]
    signature = optimiser.signature(_changes_of(row.changes))
    if (
        latest["signature"] != signature
        or latest["champion_hash"] != get_pack().content_hash
        or latest.get("method") != method()
    ):
        return None
    return latest


def guard_review(report_version: dict[str, Any] | None) -> dict[str, Any]:
    """What the guards of a report ask of a reviewer."""
    found = report_version["content"]["guards"] if report_version else []
    failed = [g for g in found if g["state"] not in engine.PASSING]
    brief = [{"id": g["id"], "title": g["title"], "words": g["words"]} for g in failed]
    effects = {g["id"]: g["effect"] for g in failed}
    return {
        "blocking": [g for g in brief if effects[g["id"]] == "block"],
        "to_acknowledge": [g for g in brief if effects[g["id"]] == "warn"],
        "needs_evidence": any(g["state"] == "not_enough_evidence" or g.get("note") for g in found),
    }


def _refuse_blocked(report_version: dict[str, Any]) -> None:
    blocking = guard_review(report_version)["blocking"]
    if blocking:
        raise ApiError(
            409,
            "guard_blocks",
            "A portfolio limit is not met: "
            f"{', '.join(g['title'] for g in blocking)}. Return the change or do not accept it.",
        )


async def add_report(
    session: AsyncSession, user: CurrentUser, proposal_id: uuid.UUID, backtest_id: uuid.UUID
) -> tuple[PolicyProposal, int]:
    """A new report version from a backtest of exactly these values against today's policy."""
    row = await proposal(session, proposal_id)
    _draft_only(row)
    run = await backtest(session, backtest_id)
    changes = _changes_of(row.changes)
    if not changes:
        raise ApiError(409, "no_changes", "This proposal changes nothing yet.")
    if stale(run):
        raise ApiError(
            409,
            "out_of_date",
            "The policy or the way figures are worked out changed after that backtest. "
            "Run it again.",
        )
    signature = optimiser.signature(changes)
    scenario = next((s for s in run.summary["scenarios"] if s["signature"] == signature), None)
    if scenario is None:
        raise ApiError(409, "different_values", "That backtest did not test these values.")
    data = await dataset(session, run.dataset_id)
    version = len(row.reports) + 1
    content = report.build(
        scenario["changes"], run.summary["champion"], scenario["result"], dataset_view(data)
    )
    row.reports = [
        *row.reports,
        {
            "version": version,
            "at": datetime.now(UTC).isoformat(),
            "by": user.name,
            "backtest_id": str(run.id),
            "signature": signature,
            "champion_hash": run.champion_hash,
            "method": method(),
            "content": content,
            "narrative": {"status": "not_requested"},
        },
    ]
    row.backtest_id = run.id
    await _audit(
        session,
        user,
        "policy_proposal.report",
        "policy_proposal",
        row.id,
        after={"version": version, "backtest_id": str(run.id)},
    )
    return row, version


def set_narrative(row: PolicyProposal, version: int, narrative: dict[str, Any]) -> None:
    row.reports = [
        {**r, "narrative": narrative} if r["version"] == version else r for r in row.reports
    ]


async def submit_proposal(
    session: AsyncSession, user: CurrentUser, proposal_id: uuid.UUID
) -> PolicyProposal:
    row = await proposal(session, proposal_id)
    _draft_only(row)
    if _current_report(row) is None:
        raise ApiError(
            409,
            "report_needed",
            "Make a report from a backtest of these values against today's policy first.",
        )
    row.state = PolicyProposalState.SUBMITTED
    row.submitted_by = uuid.UUID(user.id)
    row.submitted_at = datetime.now(UTC)
    await _audit(
        session,
        user,
        "policy_proposal.submitted",
        "policy_proposal",
        row.id,
        before={"state": "draft"},
        after={"state": "submitted"},
    )
    return row


async def review_proposal(
    session: AsyncSession,
    user: CurrentUser,
    proposal_id: uuid.UUID,
    *,
    action: str,
    note: str,
    acknowledged: Sequence[str] = (),
) -> PolicyProposal:
    states = {
        "accept": PolicyProposalState.ACCEPTED,
        "do_not_accept": PolicyProposalState.NOT_ACCEPTED,
        "return": PolicyProposalState.RETURNED,
    }
    if action not in states:
        raise ApiError(422, "unknown_action", "Choose accept, do_not_accept or return.")
    if not note.strip():
        raise ApiError(422, "note_needed", "Write a note with your review.")
    row = await proposal(session, proposal_id)
    if row.state != PolicyProposalState.SUBMITTED:
        raise ApiError(409, "not_submitted", "This proposal is not waiting for a review.")
    me = uuid.UUID(user.id)
    if me in (row.created_by, row.submitted_by):
        raise ApiError(403, "own_proposal", "A second person must review this change.")
    seen: list[str] = []
    if action == "accept":
        latest = _current_report(row)
        if latest is None:
            raise ApiError(
                409,
                "out_of_date",
                "The policy changed after this was submitted. Return it instead.",
            )
        _refuse_blocked(latest)
        warnings = guard_review(latest)["to_acknowledge"]
        missed = [g["title"] for g in warnings if g["id"] not in acknowledged]
        if missed:
            raise ApiError(
                422,
                "acknowledge_guards",
                f"Acknowledge each guard that is not passed and say why: {', '.join(missed)}.",
            )
        seen = [g["id"] for g in warnings]
    row.state = states[action]
    row.reviewed_by = me
    row.reviewed_at = datetime.now(UTC)
    row.review_note = note.strip()
    await _audit(
        session,
        user,
        f"policy_proposal.{action}",
        "policy_proposal",
        row.id,
        before={"state": "submitted"},
        after={"state": row.state.value, "acknowledged_guards": seen},
        reason=row.review_note,
    )
    return row


def proposal_summary(row: PolicyProposal, names: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "code": code_of(row),
        "title": row.title,
        "state": row.state.value,
        "origin": row.origin.value,
        "at": row.created_at.isoformat(),
        "author": names.get(row.created_by, ""),
        "reviewer": names.get(row.reviewed_by) if row.reviewed_by else None,
        "review_note": row.review_note,
        "out_of_date": row.base_hash != get_pack().content_hash,
    }


async def proposals(session: AsyncSession) -> list[dict[str, Any]]:
    rows = list(
        await session.scalars(
            sa.select(PolicyProposal).order_by(PolicyProposal.number.desc()).limit(LIST_LIMIT)
        )
    )
    names = await _names(session, [i for r in rows for i in (r.created_by, r.reviewed_by)])
    return [proposal_summary(r, names) for r in rows]


async def proposal_view(
    session: AsyncSession, user: CurrentUser, row: PolicyProposal
) -> dict[str, Any]:
    await session.flush()
    events = list(
        await session.scalars(
            sa.select(AuditEvent)
            .where(AuditEvent.entity_type == "policy_proposal", AuditEvent.entity_id == row.id)
            .order_by(AuditEvent.at, AuditEvent.id)
        )
    )
    names = await _names(
        session,
        [row.created_by, row.reviewed_by, *(e.actor_id for e in events)],
    )
    pack = await pack_of(session, row.base_hash)
    changes = _changes_of(row.changes)
    me = uuid.UUID(user.id)
    return {
        **proposal_summary(row, names),
        "changes": variants.describe(pack, changes),
        "rationale": row.rationale,
        "revises_id": str(row.revises_id) if row.revises_id else None,
        "backtest_id": str(row.backtest_id) if row.backtest_id else None,
        "reports": row.reports,
        "report_is_current": _current_report(row) is not None,
        "guard_review": guard_review(_current_report(row)),
        "may_review": row.state == PolicyProposalState.SUBMITTED
        and me not in (row.created_by, row.submitted_by),
        "history": [
            {
                "at": e.at.isoformat(),
                "action": e.action,
                "by": names.get(e.actor_id, "") if e.actor_id else "",
                "reason": e.reason,
            }
            for e in events
        ],
    }


async def export_proposal(
    session: AsyncSession, user: CurrentUser, proposal_id: uuid.UUID
) -> dict[str, Any]:
    row = await proposal(session, proposal_id)
    if row.state != PolicyProposalState.ACCEPTED:
        raise ApiError(409, "not_accepted_yet", "Only an accepted change can be exported.")
    latest = _current_report(row)
    if row.base_hash != get_pack().content_hash or latest is None:
        raise ApiError(
            409,
            "out_of_date",
            "The policy has changed since this was reviewed. Make a revision and test it again.",
        )
    _refuse_blocked(latest)
    try:
        result = export.export(_changes_of(row.changes), code_of(row), today())
    except export.ExportError as exc:
        raise ApiError(409, "export_failed", str(exc)) from exc
    await _audit(session, user, "policy_proposal.exported", "policy_proposal", row.id)
    return result


async def reviewer_notes(session: AsyncSession) -> list[dict[str, Any]]:
    """What reviewers said before: given to the advisor as data, so it can take it into account."""
    rows = await session.scalars(
        sa.select(PolicyProposal)
        .where(PolicyProposal.review_note.is_not(None))
        .order_by(PolicyProposal.reviewed_at.desc())
        .limit(10)
    )
    return [
        {"code": code_of(r), "state": r.state.value, "changes": r.changes, "note": r.review_note}
        for r in rows
    ]


async def not_accepted(session: AsyncSession) -> set[str]:
    rows = await session.scalars(
        sa.select(PolicyProposal.changes).where(
            PolicyProposal.state == PolicyProposalState.NOT_ACCEPTED
        )
    )
    return {optimiser.signature(_changes_of(changes)) for changes in rows}
