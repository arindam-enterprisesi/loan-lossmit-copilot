"""The d1 readers: the same results as the Claude readers, made from a decision model's answers.

The model is asked one typed question per value and one per table column, and says where in the
text each answer starts (``app.llm.reader``). Everything else is code: the line each value came
from, how sure the pipeline is, joining columns into rows, leaving out total and summary lines,
and reading the cells of a table by their column headings. Nothing is calculated here.

A type that ``config/document_reader.yaml`` does not give to d1, and any failed d1 call, goes to
the fallback reader (Claude), so a document is never lost to this reader.
"""

from __future__ import annotations

import asyncio
import bisect
import logging
import re
from collections.abc import Sequence
from typing import Any, get_args

import httpx

from app.llm.decider import DeciderError
from app.llm.reader import Found, ReaderConfig, Reply, ask_lines, load_reader_config
from app.llm.tasks import CLASSIFY_PAGES
from app.prompts.schemas.fields import Describe
from app.prompts.schemas.registry import REGISTRY, DocumentType
from app.services.classification import Classification, Classifier
from app.services.doc_lines import DocLine
from app.services.document_config import (
    DocumentFieldsConfig,
    Kind,
    RowSpec,
    get_document_fields,
)
from app.services.extractor import ExtractedField, ExtractionOutcome, Extractor
from app.services.normalize import normalize, parse_amount, parse_date

logger = logging.getLogger(__name__)

PROVIDER = "liquid"
CLASSIFY_PROMPT_ID = "d1-classify@1"
EXTRACT_PROMPT_ID = "d1-read@1"

_MAX_ROWS = 64  # the most answers one column question can return
_MISSING = "_missing"
_MONEY = re.compile(r"-?\$?\(?\d[\d,]*\.\d+\)?(?:\s?(?:CR|DR)\b)?%?")
_NUMBER = re.compile(r"-?\$?\(?\d[\d,]*(?:\.\d+)?\)?%?")
_DATE = re.compile(
    r"\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|[A-Z][a-z]{2,8}\.? \d{1,2},? \d{4}"
)
_TICK_BOX = re.compile(r"^\[\s*\S?\s*\]\s*")
# An identity number printed after a name on the same line; a stored value must not carry it.
_ID_TAIL = re.compile(r"[\s,;]+(?:SSN|TIN|social security (?:number|no))\b.*$", re.IGNORECASE)
_RANK = {"low": 0, "medium": 1, "high": 2}


def _cells(line: str) -> list[str]:
    """A table row's cells; a line that is not a table row is one cell."""
    return [cell.strip() for cell in line.split("|")]


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def as_printed(kind: Kind, text: str) -> str | None:
    """The value inside the text the model pointed at: one cell, and for a number or a date only
    the number or date itself. The characters are the document's own."""
    cells = _cells(text)
    if kind in ("amount", "number"):
        cell = next((c for c in cells if any(ch.isdigit() for ch in c)), None)
        if cell is None:
            return None
        if parse_amount(cell) is not None:
            return cell
        found = _MONEY.search(cell) or _NUMBER.search(cell)
        return found.group() if found else cell
    first = next((c for c in cells if c), "")
    if kind == "date" and parse_date(first) is None:
        found = _DATE.search(" ".join(cells))
        if found:
            return found.group()
    return _ID_TAIL.sub("", _TICK_BOX.sub("", first)) or None


def _certainty(config: ReaderConfig, found: float, confidence: float | None) -> str:
    limits = config.certainty
    if found < limits.low_found or (confidence is not None and confidence < limits.low_confidence):
        return "low"
    if found >= limits.high_found and (confidence is None or confidence >= limits.high_confidence):
        return "high"
    return "medium"


def _described(model: Any, name: str) -> str:
    notes = (m.text for m in model.model_fields[name].metadata if isinstance(m, Describe))
    return next(notes, name.replace("_", " "))


def _row_model(info: Any) -> Any | None:
    args = get_args(info.annotation)
    return args[0] if args and hasattr(args[0], "model_fields") else None


def _value_question(kind: Kind, label: str, note: str) -> dict[str, str]:
    wanted = {"amount": "number", "number": "number", "date": "date"}.get(kind, "text")
    words = f"Read this value from the document: {label}. {note}"
    if wanted == "text":
        words += " Give only the value itself, without its label or anything else on the line."
    return {"type": wanted, "instructions": words}


def _column_question(what: str, note: str) -> dict[str, Any]:
    return {
        "type": "spans",
        "instructions": f"For every row of this list: {what} Return only this part of each row: "
        f"{note}",
        "max": _MAX_ROWS,
    }


def _cells_by_heading(
    lines: Sequence[str], at: int, headings: dict[str, list[str]], first: str
) -> dict[str, str] | None:
    """The row's cells named by the heading row above it; None when the page has no such table.

    Two headings may mean one column (Deposits and Withdrawals are both the amount): the filled
    cell is the value. ``first`` names the row's first column when its heading is not listed.
    """
    parts = _cells(lines[at])
    if len(parts) < 2:
        return None
    wanted = {alias: part for part, aliases in headings.items() for alias in aliases}
    for above in range(at - 1, -1, -1):
        names = _cells(lines[above])
        if len(names) != len(parts):
            continue
        keys = [wanted.get(_plain(name)) for name in names]
        if any(key and key != first for key in keys):
            read: dict[str, str] = {}
            for key, cell in zip(keys, parts, strict=True):
                if key and not read.get(key):
                    read[key] = cell
            read.setdefault(first, parts[0])
            return read
    return None


def _sign_heading(
    lines: Sequence[str], at: int, amount: str, doc_type: str, fields: DocumentFieldsConfig
) -> str | None:
    """The heading of a deposit or withdrawal column the amount stands in, if the table has one."""
    parts = _cells(lines[at])
    if amount not in parts or len(parts) < 2:
        return None
    index = parts.index(amount)
    for above in range(at - 1, -1, -1):
        names = _cells(lines[above])
        if len(names) == len(parts) and fields.sign_for_column(doc_type, names[index]):
            return names[index]
    return None


class D1Extractor:
    """Reads the fields of the types d1 is set to read; the fallback reads everything else."""

    def __init__(
        self,
        fallback: Extractor,
        *,
        config: ReaderConfig | None = None,
        fields: DocumentFieldsConfig | None = None,
        transport: httpx.BaseTransport | None = None,
        wait: float = 1.0,
    ) -> None:
        self._fallback = fallback
        self._config = config
        self._fields = fields
        self._transport = transport
        self._wait = wait
        self.input_tokens = 0

    async def extract(self, doc_type: str, lines: Sequence[DocLine]) -> ExtractionOutcome:
        config = self._config or load_reader_config()
        if doc_type not in config.types or not lines:
            return await self._fallback.extract(doc_type, lines)
        model = REGISTRY[DocumentType(doc_type)].fields_model
        if model is None:
            return await self._fallback.extract(doc_type, lines)
        try:
            return await self._read(doc_type, model, lines, config)
        except (DeciderError, KeyError, TypeError, ValueError) as exc:
            logger.warning(
                "d1 extract failed doc_type=%s: %s; using the fallback reader",
                doc_type,
                type(exc).__name__,
            )
            return await self._fallback.extract(doc_type, lines)

    async def _ask(
        self, lines: Sequence[str], questions: dict[str, Any], config: ReaderConfig
    ) -> Reply:
        reply = await asyncio.to_thread(
            ask_lines, lines, questions, config, transport=self._transport, wait=self._wait
        )
        self.input_tokens += reply.input_tokens
        return reply

    async def _read(
        self, doc_type: str, model: Any, lines: Sequence[DocLine], config: ReaderConfig
    ) -> ExtractionOutcome:
        fields = self._fields or get_document_fields()
        pages: dict[int, list[DocLine]] = {}
        for line in lines:
            pages.setdefault(line.page, []).append(line)
        ordered = [pages[number] for number in sorted(pages)]
        size = config.max_pages_per_call
        batches = [
            [line for page in ordered[i : i + size] for line in page]
            for i in range(0, len(ordered), size)
        ]
        lists = {
            name: row for name, info in model.model_fields.items() if (row := _row_model(info))
        }
        scalars = [name for name in model.model_fields if name not in lists]

        questions: dict[str, Any] = {}
        for name in scalars:
            mine = fields.rename(doc_type, name)
            questions[name] = _value_question(
                fields.kind_of(doc_type, mine),
                fields.field_label(doc_type, mine),
                _described(model, name),
            )
        if len(batches) == 1:  # a batch of a longer document is missing pages by design
            questions[_MISSING] = {
                "type": "noul",
                "instructions": "Is part of this document missing, for example a page that its "
                "page numbering promises, or the end of a table?",
            }
        columns: dict[str, Any] = {}
        for source, row in lists.items():
            what = _described(model, source)
            for part in row.model_fields:
                if part != "column":  # the column heading is found by code
                    columns[f"{source}.{part}"] = _column_question(what, _described(row, part))

        def texts(chunk: Sequence[DocLine]) -> list[str]:
            return [line.layout or line.text for line in chunk]

        value_replies, table_replies = await asyncio.gather(
            asyncio.gather(*(self._ask(texts(b), questions, config) for b in batches)),
            asyncio.gather(
                *(self._ask(texts(p), columns, config) for p in (ordered if columns else []))
            ),
        )

        result: dict[str, ExtractedField] = {}
        for name in scalars:
            mine = fields.rename(doc_type, name)
            kind = fields.kind_of(doc_type, mine)
            read: list[tuple[str, str, str]] = []  # value, line ref, certainty
            for batch, reply in zip(batches, value_replies, strict=True):
                hit = reply.value(name)
                if hit is None:
                    continue
                value = as_printed(kind, hit.text)
                if value is not None:
                    sure = _certainty(config, hit.found, hit.confidence)
                    read.append((value, batch[hit.line].ref, sure))
            if not read:
                continue
            value, ref, sure = read[0]
            if len({normalize(kind, v) or v for v, _, _ in read}) > 1:
                result[mine] = ExtractedField(value, [ref], "low")  # the pages disagree
            else:
                best = max((s for _, _, s in read), key=_RANK.__getitem__)
                result[mine] = ExtractedField(
                    value, list(dict.fromkeys(r for _, r, _ in read)), best
                )

        signals: list[str] = []
        missing = value_replies[0].answers[_MISSING]["noul"] if len(batches) == 1 else 0
        if missing >= config.missing_min_probability:
            signals.append("Part of the document may be missing.")
        rows_config = {row.source: row for row in fields.rows(doc_type)}
        for source, row in lists.items():
            spec = rows_config.get(source) or RowSpec(
                source=source, prefix=f"{source}_", parts={p: "text" for p in row.model_fields}
            )
            table, more = self._rows(doc_type, source, row, ordered, table_replies, config, fields)
            if more:
                signals.append(f"A page may hold more {source.replace('_', ' ')} rows than read.")
            for number, cells in enumerate(table, start=1):
                for part, field in cells.items():
                    result[spec.field_name(number, part)] = field

        logger.info(
            "d1 extract doc_type=%s pages=%d calls=%d input_tokens=%d",
            doc_type,
            len(ordered),
            len(value_replies) + len(table_replies),
            sum(r.input_tokens for r in [*value_replies, *table_replies]),
        )
        return ExtractionOutcome(
            fields=result,
            signals=signals,
            provider=PROVIDER,
            model=config.model,
            prompt_id=EXTRACT_PROMPT_ID,
        )

    def _rows(
        self,
        doc_type: str,
        source: str,
        row_model: Any,
        pages: Sequence[Sequence[DocLine]],
        replies: Sequence[Reply],
        config: ReaderConfig,
        fields: DocumentFieldsConfig,
    ) -> tuple[list[dict[str, ExtractedField]], bool]:
        """One table's rows, in document order, and whether a page may hold more than were read."""
        spec = next((r for r in fields.rows(doc_type) if r.source == source), None)
        kinds: dict[str, Kind] = spec.parts if spec else {}
        columns = [c for c in row_model.model_fields if c != "column"]
        anchor = columns[0]
        headings = config.columns.get(doc_type, {}).get(source)
        totals = config.total_rows.get(doc_type, [])
        needed = config.repeats_need.get(doc_type)

        table: list[dict[str, ExtractedField]] = []
        earlier: set[str] = set()
        more = False
        for page, reply in zip(pages, replies, strict=True):
            texts = [line.layout or line.text for line in page]
            found: dict[str, list[Found]] = {c: reply.spans(f"{source}.{c}") for c in columns}
            more = more or any(len(v) >= _MAX_ROWS for v in found.values())
            # A row is a line holding the first column; the other columns join the row on the
            # same line, or the nearest one above (an account printed over several lines).
            rows = {f.line: {anchor: f} for f in found[anchor]}
            order = sorted(rows)
            for column in columns[1:]:
                for hit in found[column]:
                    index = bisect.bisect_right(order, hit.line) - 1
                    if index >= 0:
                        rows[order[index]].setdefault(column, hit)

            here: set[str] = set()
            for at in order:
                sure = rows[at][anchor].found
                values = {p: (f.text, f.line, f.found) for p, f in rows[at].items()}
                cells = _cells_by_heading(texts, at, headings, anchor) if headings else None
                for part, text in (cells or {}).items():  # the page's columns beat d1's answer
                    if text:
                        values[part] = (text, at, sure)
                    else:
                        values.pop(part, None)

                name = _plain(values[anchor][0]) if anchor in values else ""
                name = re.sub(r" year to date$", "", name)
                if any(name == t or name.startswith(f"{t} ") for t in totals):
                    continue
                # listed on an earlier page and nothing new here: a summary page, not a new row
                if needed and name in earlier and not (cells and cells.get(needed)):
                    continue
                here.add(name)

                row: dict[str, ExtractedField] = {}
                for part, (text, line, score) in values.items():
                    value = as_printed(kinds.get(part, "text"), text)
                    if value is not None:
                        certainty = _certainty(config, score, None)
                        row[part] = ExtractedField(value, [page[line].ref], certainty)
                if spec and spec.sign_column and spec.amount_part in row:
                    amount = row[spec.amount_part]
                    heading = _sign_heading(texts, at, amount.value or "", doc_type, fields)
                    if heading:
                        row[spec.sign_column] = ExtractedField(
                            heading, amount.lines, amount.certainty
                        )
                        row[spec.amount_part] = ExtractedField(
                            amount.value,
                            amount.lines,
                            amount.certainty,
                            fields.sign_for_column(doc_type, heading),
                        )
                if row:
                    table.append(row)
            earlier |= here
        return table, more


class D1Classifier:
    """Chooses the document type with d1; the fallback does it when the call fails."""

    def __init__(
        self,
        fallback: Classifier,
        *,
        config: ReaderConfig | None = None,
        transport: httpx.BaseTransport | None = None,
        wait: float = 1.0,
    ) -> None:
        self._fallback = fallback
        self._config = config
        self._transport = transport
        self._wait = wait
        self.input_tokens = 0

    async def classify(self, lines: Sequence[DocLine]) -> Classification:
        config = self._config or load_reader_config()
        first = [line for line in lines if line.page <= CLASSIFY_PAGES]
        if not first:
            return await self._fallback.classify(lines)
        options = {spec.doc_type.value: spec.description for spec in REGISTRY.values()}
        options[DocumentType.UNRECOGNIZED.value] = "None of the other types."
        questions: dict[str, dict[str, Any]] = {
            "type": {
                "type": "choice",
                "instructions": "What type of document is this?",
                "criteria": options,
            },
            "title": {
                "type": "text",
                "instructions": "The title or heading that shows what kind of document this is.",
            },
        }
        try:
            reply = await asyncio.to_thread(
                ask_lines,
                [line.text for line in first],
                questions,
                config,
                transport=self._transport,
                wait=self._wait,
            )
            probabilities = reply.answers["type"]["probabilities"]
            doc_type = max(options, key=lambda name: float(probabilities.get(name, 0)))
            probability = float(probabilities[doc_type])
            title = reply.value("title")
        except (DeciderError, KeyError, TypeError, ValueError) as exc:
            logger.warning("d1 classify failed: %s; using the fallback reader", type(exc).__name__)
            return await self._fallback.classify(lines)
        self.input_tokens += reply.input_tokens
        logger.info("d1 classify input_tokens=%d", reply.input_tokens)
        if probability >= config.type_min_probability:
            certainty = "high"
        else:
            certainty = "medium" if probability >= 0.5 else "low"
        return Classification(
            doc_type=doc_type,
            certainty=certainty,
            justification_line_ids=[first[title.line if title else 0].ref],
            unknown_line_ids=[],
            provider=PROVIDER,
            model=config.model,
            prompt_id=CLASSIFY_PROMPT_ID,
        )
