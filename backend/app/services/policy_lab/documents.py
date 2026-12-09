"""Uploaded policy documents: text with line IDs, rules checked in code, reviewed by a person.

The model only reads. Code checks that each quote is really on the lines it cites and that the
value is really in the quote, then compares with today's policy. A correction is added next to the
original, never over it. Nothing here changes the policy.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError
from app.db.enums import PolicyProposalOrigin, PolicyWorkStatus
from app.db.models import PolicyDocument, PolicyProposal
from app.llm.checks import numbers_in
from app.services import audit
from app.services.credit_policy import DECISION_WORDING, MEANINGS, PolicyPack
from app.services.ingestion import IngestionError, parse_file
from app.services.policy_lab import service
from app.services.policy_lab.settings import get_settings
from app.services.security import CurrentUser
from app.storage import Storage, StorageError

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 40
TEXT_DPI = 72  # only the text layer is used here
WORDS = (
    "one", "two", "three", "four", "five", "six",
    "seven", "eight", "nine", "ten", "eleven", "twelve",
)  # fmt: skip
NUMBER_WORDS = {word: number for number, word in enumerate(WORDS, start=1)}
CLASSES = ("mandatory", "configurable", "conditional", "exception_based")


def masked(text: str) -> str:
    """The document's own wording, with the words the app never shows covered."""
    return DECISION_WORDING.sub("[...]", text)


def executable_keys(pack: PolicyPack, on: date) -> dict[str, str]:
    """Policy keys a statement can be matched to, with their meaning."""
    settings = get_settings()
    skip = {*settings.unused, "rate_low", "rate_standard", "rate_elevated", "revised_terms_days"}
    return {
        key: f"{MEANINGS[key].format(v='a number')} [unit: {parameter.unit}]"
        for key in MEANINGS
        if key not in skip and (parameter := pack.parameter(key, on)) is not None
    }


def value_in_quote(value: Decimal, quote: str) -> bool:
    """Whether the number is in the words: as written, as a percentage, years or a number word."""
    found = numbers_in(quote.replace("%", " ").replace("$", " "))
    words = quote.lower().replace("-", " ").split()
    found |= {Decimal(NUMBER_WORDS[w]) for w in words if w in NUMBER_WORDS}
    return any(candidate in found for candidate in (value, value * 100, value / 12))


def _decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def compare(statements: Sequence[dict[str, Any]], pack: PolicyPack, on: date) -> dict[str, Any]:
    """Mark each statement against today's policy. ``verified`` comes from the quote check."""
    settings = get_settings()
    keys = executable_keys(pack, on)
    rules: list[dict[str, Any]] = []
    by_key: dict[str, list[dict[str, Any]]] = {}
    for number, statement in enumerate(statements, start=1):
        key = statement.get("parameter_key")
        key = key if key in keys else None
        value = _decimal(statement.get("value"))
        parameter = pack.parameter(key, on) if key else None
        flags = []
        if not statement.get("verified"):
            flags.append("quote_not_found")
        if value is not None and not value_in_quote(value, statement.get("quote") or ""):
            flags.append("value_not_in_quote")
        if key is None:
            status = "not_executable"
        elif value is None or flags or statement.get("certainty") == "low":
            status = "unclear"
        elif parameter is not None and Decimal(parameter.value or "0") == value:
            status = "matches"
        else:
            status = "differs"
        rule = {
            **statement,
            "id": f"X-{number:02d}",
            "parameter_key": key,
            "parameter_id": parameter.id if parameter else None,
            "value": None if value is None else f"{value:f}",
            "today": parameter.value if parameter else None,
            "status": status,
            "flags": flags,
            "locked": key is not None and not settings.changeable(key),
            "reviews": [],
        }
        rules.append(rule)
        if key and value is not None and not flags:
            by_key.setdefault(key, []).append(rule)
    for found in by_key.values():
        if len({Decimal(r["value"]) for r in found}) > 1:
            for rule in found:
                rule["status"] = "conflicting"
        elif len(found) > 1:
            for rule in found:
                rule["flags"] = [*rule["flags"], "stated_more_than_once"]
    missing = [
        {"key": key, "parameter_id": parameter.id}
        for key in keys
        if key not in by_key and (parameter := pack.parameter(key, on)) is not None
    ]
    return {"rules": rules, "missing": missing}


def current(rule: dict[str, Any]) -> dict[str, Any]:
    """The rule as it stands after its reviews. The extracted values stay as they were."""
    state, value, rule_class = "to_review", rule["value"], rule["suggested_class"]
    for review in rule["reviews"]:
        state = {"confirm": "confirmed", "correct": "confirmed", "reject": "rejected"}[
            review["action"]
        ]
        value = review.get("value") or value
        rule_class = review.get("rule_class") or rule_class
    return {"state": state, "value": value, "class": rule_class}


def view(row: PolicyDocument, *, full: bool = True) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": str(row.id),
        "file_name": row.file_name,
        "status": row.status.value,
        "error": row.error,
        "at": row.created_at.isoformat(),
    }
    if full:
        content = row.rules or {}
        result["rules"] = [
            {
                **rule,
                "quote": masked(rule.get("quote") or ""),
                "condition": masked(rule["condition"]) if rule.get("condition") else None,
                "exception": masked(rule["exception"]) if rule.get("exception") else None,
                "current": current(rule),
            }
            for rule in content.get("rules", [])
        ]
        result["missing"] = content.get("missing", [])
        result["lines"] = [{"id": ln["id"], "text": masked(ln["text"])} for ln in row.lines]
    return result


async def document(session: AsyncSession, document_id: uuid.UUID) -> PolicyDocument:
    row = await session.get(PolicyDocument, document_id)
    if row is None:
        raise ApiError(404, "not_found", "Document not found")
    return row


async def documents(session: AsyncSession) -> list[PolicyDocument]:
    rows = await session.scalars(
        sa.select(PolicyDocument).order_by(PolicyDocument.created_at.desc()).limit(30)
    )
    return list(rows)


def read_lines(data: bytes) -> list[dict[str, Any]]:
    parsed = parse_file(data, "application/pdf", TEXT_DPI)
    if len(parsed.pages) > MAX_PAGES:
        raise ApiError(422, "too_many_pages", f"Upload at most {MAX_PAGES} pages.")
    return [
        {"id": f"p{page.page_no}-L{n}", "page": page.page_no, "line": n, "text": line.text}
        for page in parsed.pages
        for n, line in enumerate(page.lines, start=1)
    ]


async def create(
    session: AsyncSession, user: CurrentUser, file_name: str, data: bytes, storage: Storage
) -> tuple[PolicyDocument, bool]:
    """The document, and whether it is new. The same file is not read twice."""
    if len(data) > MAX_BYTES or not data.startswith(b"%PDF"):
        raise ApiError(422, "not_a_pdf", "Upload a PDF of at most 10 MB.")
    digest = hashlib.sha256(data).hexdigest()
    existing = await session.scalar(
        sa.select(PolicyDocument)
        .where(PolicyDocument.sha256 == digest, PolicyDocument.status != PolicyWorkStatus.FAILED)
        .limit(1)
    )
    if existing is not None:
        return existing, False
    try:
        lines = await asyncio.to_thread(read_lines, data)
    except IngestionError as exc:
        raise ApiError(422, "unreadable", f"The file cannot be used: {exc.reason}.") from exc
    if not lines:
        raise ApiError(422, "no_text", "No text could be read. Scanned pages are not supported.")
    row = PolicyDocument(
        file_name=file_name[:200] or "policy.pdf",
        sha256=digest,
        status=PolicyWorkStatus.QUEUED,
        lines=lines,
        rules={},
        uploaded_by=uuid.UUID(user.id),
    )
    session.add(row)
    await session.flush()
    try:
        await asyncio.to_thread(storage.put, f"policy-lab/{row.id}.pdf", data, "application/pdf")
    except StorageError as exc:
        raise ApiError(502, "storage_failed", "The file could not be stored.") from exc
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role,
        action="policy_document.uploaded",
        entity_type="policy_document",
        entity_id=row.id,
        after={"sha256": digest},
    )
    await session.refresh(row)
    return row, True


async def review_rule(
    session: AsyncSession,
    user: CurrentUser,
    document_id: uuid.UUID,
    rule_id: str,
    *,
    action: str,
    value: str | None = None,
    rule_class: str | None = None,
    note: str = "",
) -> PolicyDocument:
    if action not in ("confirm", "correct", "reject"):
        raise ApiError(422, "unknown_action", "Choose confirm, correct or reject.")
    if action in ("correct", "reject") and not note.strip():
        raise ApiError(422, "note_needed", "Say why.")
    if action == "correct" and not value and not rule_class:
        raise ApiError(422, "nothing_corrected", "Give the corrected value or class.")
    if value and _decimal(value) is None:
        raise ApiError(422, "not_a_number", "The value must be a number.")
    if rule_class and rule_class not in CLASSES:
        raise ApiError(422, "unknown_class", f"The class must be one of: {', '.join(CLASSES)}.")
    row = await document(session, document_id)
    rules = (row.rules or {}).get("rules", [])
    if not any(r["id"] == rule_id for r in rules):
        raise ApiError(404, "not_found", "Rule not found")
    review = {
        "action": action,
        "value": value.strip() if value else None,
        "rule_class": rule_class,
        "note": note.strip(),
        "by": user.name,
        "at": datetime.now(UTC).isoformat(),
    }
    row.rules = {
        **row.rules,
        "rules": [
            {**r, "reviews": [*r["reviews"], review]} if r["id"] == rule_id else r for r in rules
        ],
    }
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role,
        action=f"policy_rule.{action}",
        entity_type="policy_document",
        entity_id=row.id,
        after={"rule": rule_id, "value": review["value"], "class": rule_class},
        reason=review["note"] or None,
    )
    return row


async def make_challenger(
    session: AsyncSession, user: CurrentUser, document_id: uuid.UUID
) -> tuple[PolicyProposal, list[str]]:
    """A draft from the confirmed values that differ. Locked ones are listed for the owner."""
    row = await document(session, document_id)
    settings = get_settings()
    wanted: dict[str, Decimal] = {}
    locked: list[str] = []
    for rule in (row.rules or {}).get("rules", []):
        now = current(rule)
        pid, key = rule["parameter_id"], rule["parameter_key"]
        value = _decimal(now["value"])
        if now["state"] != "confirmed" or pid is None or key is None or value is None:
            continue
        if _decimal(rule["today"]) == value:
            continue
        if not settings.changeable(key):
            locked.append(pid)
            continue
        if wanted.get(pid, value) != value:
            raise ApiError(
                409,
                "conflicting_values",
                f"Two confirmed rules give different values for {pid}. Reject one of them.",
            )
        wanted[pid] = value
    if not wanted:
        raise ApiError(
            409,
            "nothing_to_change",
            "No confirmed rule differs from today's policy in a value that may change.",
        )
    proposal = await service.create_proposal(
        session,
        user,
        title=f"From {row.file_name}",
        changes=[{"parameter_id": p, "value": f"{v:f}"} for p, v in wanted.items()],
        origin=PolicyProposalOrigin.DOCUMENT,
        rationale=f"Confirmed rules read from the uploaded document {row.file_name}.",
    )
    return proposal, sorted(set(locked))
