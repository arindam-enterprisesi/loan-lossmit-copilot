"""Table rows, with their columns put back (illustrative settings in config/ingestion.yaml).

A line of text keeps no columns: ``Bonus 105.57 2,002.40`` does not say that Hours and Rate are
empty. Both readers know where each word sits, so a row under a header is rewritten as
``Bonus |  |  | 105.57 | 2,002.40``. The stored text and line numbers do not change; this is a
second reading of the same row, given to the model that pulls out values.

Positions are fractions of the page width. They are page geometry, not money, so floats are fine.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.services.ingestion_config import TableSettings

Word = tuple[str, float, float]  # text, left edge, right edge
_DIGIT = re.compile(r"\d")


@dataclass(frozen=True)
class Cell:
    text: str
    x0: float
    x1: float


def cells_from_words(words: Sequence[Word], gap: float) -> tuple[Cell, ...]:
    """Words closer together than ``gap`` belong to one cell."""
    cells: list[Cell] = []
    for text, x0, x1 in sorted(words, key=lambda w: w[1]):
        if cells and x0 - cells[-1].x1 < gap:
            last = cells[-1]
            cells[-1] = Cell(f"{last.text} {text}", last.x0, max(last.x1, x1))
        else:
            cells.append(Cell(text, x0, x1))
    return tuple(cells)


def _is_header(row: Sequence[Cell], settings: TableSettings) -> bool:
    return len(row) >= settings.min_header_cells and not any(_DIGIT.search(c.text) for c in row)


def _column(cell: Cell, header: Sequence[Cell], tolerance: float) -> int | None:
    """The column a cell sits under, however it is aligned (left, right or centred)."""

    def off(column: Cell) -> float:
        return min(
            abs(cell.x0 - column.x0),
            abs(cell.x1 - column.x1),
            abs((cell.x0 + cell.x1) - (column.x0 + column.x1)) / 2,
        )

    best = min(range(len(header)), key=lambda i: off(header[i]))
    if off(header[best]) <= tolerance:
        return best
    overlapping = [i for i, h in enumerate(header) if cell.x0 < h.x1 and h.x0 < cell.x1]
    return overlapping[0] if overlapping else None


def layout_rows(rows: Sequence[Sequence[Cell]], settings: TableSettings) -> list[str | None]:
    """For each line of a page, its row with column separators, or ``None`` outside a table."""
    out: list[str | None] = []
    header: Sequence[Cell] = ()
    for row in rows:
        if _is_header(row, settings):
            header = row
            out.append(" | ".join(cell.text for cell in row))
            continue
        columns = [_column(c, header, settings.align_tolerance) for c in row] if header else []
        # A lone cell under the first column is a heading or a footer, not a row of the table. Under
        # a later column it is the rest of a wrapped description.
        if not columns or None in columns or (len(row) == 1 and columns[0] == 0):
            header = ()
            out.append(None)
            continue
        placed = [""] * len(header)
        for cell, column in zip(row, columns, strict=True):
            assert column is not None
            placed[column] = f"{placed[column]} {cell.text}".strip()
        out.append(" | ".join(placed))
    return out
