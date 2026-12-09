"""The case event log (research R17, task T031): what people, stages and agents did on a case.

A read-only merge of what is already recorded: audit events (people and stages), agent runs (model
calls), agent tool calls and analysis runs (calculations). There is no log table of its own, so the
log cannot disagree with them.

A summary is built here from IDs, statuses and counts only. Nothing a record holds as free text, a
reason or a document value is copied: an audit field reaches a summary only if its name is listed
and its value looks like a code.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AgentRun, AgentToolCall, AnalysisRun, AuditEvent

# The audit fields a summary may show, in the order it shows them.
SHOWN = (
    "outcome",
    "status",
    "stage",
    "agent",
    "kind",
    "feature",
    "version",
    "report_status",
    "review_state",
    "report_version",
    "pending_conditions",
    "overall_status",
    "overall",
    "lines",
    "prompt_id",
    "options",
    "section",
    "type",  # which case communication
    "rule",  # which timing rule
    "step",  # which held step
)
CODE = re.compile(r"^[a-z0-9_.@-]{1,64}$")
KEY_WIDTH = 20  # numeric keys are padded so that they order as text


class CursorError(ValueError):
    """A cursor this log did not give."""


@dataclass(frozen=True)
class LogEvent:
    at: datetime
    actor_id: uuid.UUID | None
    role: str
    action: str
    item_type: str
    item_id: str | None
    summary: str


def _code(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, str | int):
        return None
    text = str(value)
    return text if CODE.match(text) else None


def _detail(after: dict[str, Any] | None) -> str:
    parts = []
    for name in SHOWN:
        value = (after or {}).get(name)
        if isinstance(value, dict):
            listed = [f"{k} {v}" for k, v in value.items() if _code(k) and _code(v)]
            if listed:
                parts.append(", ".join(listed))
        elif (text := _code(value)) is not None:
            parts.append(f"{name.replace('_', ' ')} {text}")
    return "; ".join(parts)


def _audit(row: AuditEvent) -> LogEvent:
    detail = _detail(row.after)
    return LogEvent(
        at=row.at,
        actor_id=row.actor_id,
        role=row.role,
        action=row.action,
        item_type=row.entity_type,
        item_id=str(row.entity_id) if row.entity_id else None,
        summary=f"{row.action}: {detail}" if detail else row.action,
    )


def _agent_run(row: AgentRun) -> LogEvent:
    summary = f"{row.agent.value} attempt {row.attempt}: {row.status.value}"
    if row.input_tokens is not None and row.output_tokens is not None:
        summary += f" ({row.input_tokens} tokens in, {row.output_tokens} out)"
    return LogEvent(
        at=row.finished_at or row.started_at or row.created_at,
        actor_id=None,
        role="agent",
        action=f"agent.{row.agent.value}",
        item_type="agent_run",
        item_id=str(row.id),
        summary=summary,
    )


def _tool_call(row: AgentToolCall) -> LogEvent:
    summary = f"{row.agent.value} used {row.tool}: {len(row.evidence_refs)} evidence references"
    if row.error:
        summary += "; the call did not complete"
    return LogEvent(
        at=row.started_at or row.created_at,
        actor_id=None,
        role="agent",
        action=f"agent.tool.{row.tool}",
        item_type="agent_tool_call",
        item_id=str(row.id),
        summary=summary,
    )


def _analysis_run(row: AnalysisRun) -> LogEvent:
    return LogEvent(
        at=row.started_at or row.created_at,
        actor_id=row.created_by,
        role="user" if row.created_by else "worker",
        action=f"calculation.{row.feature.value}",
        item_type="analysis_run",
        item_id=str(row.id),
        summary=f"{row.feature.value} run {row.id}: {row.status.value}",
    )


# source -> (model, the time an entry happened, the key that orders entries of one time)
_SOURCES: dict[str, tuple[Any, Any, Any]] = {
    "agent_run": (
        AgentRun,
        sa.func.coalesce(AgentRun.finished_at, AgentRun.started_at, AgentRun.created_at),
        sa.cast(AgentRun.id, sa.Text),
    ),
    "audit": (
        AuditEvent,
        AuditEvent.at,
        sa.func.lpad(sa.cast(AuditEvent.id, sa.Text), KEY_WIDTH, "0"),
    ),
    "calculation": (
        AnalysisRun,
        sa.func.coalesce(AnalysisRun.started_at, AnalysisRun.created_at),
        sa.cast(AnalysisRun.id, sa.Text),
    ),
    "tool_call": (
        AgentToolCall,
        sa.func.coalesce(AgentToolCall.started_at, AgentToolCall.created_at),
        sa.func.lpad(sa.cast(AgentToolCall.seq, sa.Text), KEY_WIDTH, "0"),
    ),
}
_BUILD: dict[str, Any] = {
    "agent_run": _agent_run,
    "audit": _audit,
    "calculation": _analysis_run,
    "tool_call": _tool_call,
}


def _encode(at: datetime, source: str, key: str) -> str:
    return base64.urlsafe_b64encode(json.dumps([at.isoformat(), source, key]).encode()).decode()


def _decode(cursor: str) -> tuple[datetime, str, str]:
    try:
        at, source, key = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        found = datetime.fromisoformat(at)
    except (binascii.Error, ValueError, TypeError) as exc:
        raise CursorError("not a cursor of this log") from exc
    if source not in _SOURCES or not isinstance(key, str) or found.tzinfo is None:
        raise CursorError("not a cursor of this log")
    return found, source, key


async def page(
    session: AsyncSession, case_id: uuid.UUID, *, cursor: str | None = None, limit: int = 50
) -> tuple[list[LogEvent], str | None]:
    """Up to ``limit`` of the case's events, newest first, and the cursor of the next page (None
    at the end)."""
    entries = sa.union_all(
        *(
            sa.select(sa.literal(source).label("source"), at.label("at"), key.label("key")).where(
                model.case_id == case_id
            )
            for source, (model, at, key) in _SOURCES.items()
        )
    ).subquery()
    order = (entries.c.at, entries.c.source, entries.c.key)
    query = sa.select(entries).order_by(*(c.desc() for c in order)).limit(limit + 1)
    if cursor is not None:
        at, source, key = _decode(cursor)
        query = query.where(
            sa.tuple_(*order)
            < sa.tuple_(sa.literal(at, entries.c.at.type), sa.literal(source), sa.literal(key))
        )
    found = (await session.execute(query)).all()
    shown = found[:limit]
    built: dict[tuple[str, str], LogEvent] = {}
    for source, (model, _, key) in _SOURCES.items():
        wanted = [row.key for row in shown if row.source == source]
        if not wanted:
            continue
        # The key is labelled: unnamed, a cast of the ID is taken for the entity's own ID column.
        rows = await session.execute(sa.select(model, key.label("log_key")).where(key.in_(wanted)))
        for record, record_key in rows.all():
            built[(source, record_key)] = _BUILD[source](record)
    last = shown[-1] if len(found) > limit else None
    return (
        [built[(row.source, row.key)] for row in shown],
        _encode(last.at, last.source, last.key) if last else None,
    )
