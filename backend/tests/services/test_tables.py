"""Table rows keep their columns. Positions are fractions of the page width."""

from __future__ import annotations

import pytest

from app.services.ingestion import add_layout, parse_pdf
from app.services.ingestion_config import get_ingestion_config
from app.services.ocr import Word, lines_from_words, to_ocr_lines
from app.services.tables import Cell, cells_from_words, layout_rows
from tests.conftest import Rendered

SETTINGS = get_ingestion_config().tables


def left(text: str, x: float, width: float = 0.08) -> Cell:
    return Cell(text, x, x + width)


def right(text: str, x: float, width: float = 0.07) -> Cell:
    return Cell(text, x - width, x)


def laid_out(*rows: list[Cell]) -> list[str | None]:
    return layout_rows(rows, SETTINGS)


HEADER = [left("Date", 0.08), left("Description", 0.21), right("Out", 0.60), right("In", 0.75)]


def test_an_amount_says_which_column_it_is_in() -> None:
    out = laid_out(
        HEADER,
        [left("2026-11-02", 0.08), left("TRANSFER 4471", 0.21, 0.16), right("250.00", 0.60)],
        [left("2026-11-03", 0.08), left("XFER 8820", 0.21), right("900.00", 0.75)],
    )
    assert out == [
        "Date | Description | Out | In",
        "2026-11-02 | TRANSFER 4471 | 250.00 | ",
        "2026-11-03 | XFER 8820 |  | 900.00",
    ]


def test_a_wrapped_description_stays_in_its_column_and_the_table_goes_on() -> None:
    out = laid_out(
        HEADER,
        [left("2026-11-02", 0.08), left("STANDING ORDER", 0.21, 0.16), right("250.00", 0.60)],
        [left("TO SAVINGS", 0.21)],
        [left("2026-11-03", 0.08), left("XFER", 0.21), right("9.00", 0.75)],
    )
    assert out[2] == " | TO SAVINGS |  | "
    assert out[3] == "2026-11-03 | XFER |  | 9.00"


def test_a_lone_line_at_the_left_ends_the_table() -> None:
    out = laid_out(
        HEADER,
        [left("PAY SUMMARY", 0.08, 0.14)],
        [left("2026-11-03", 0.08), left("XFER", 0.21), right("9.00", 0.75)],
    )
    assert out == ["Date | Description | Out | In", None, None]


def test_ordinary_text_is_left_alone() -> None:
    assert laid_out(
        [left("Opening balance", 0.08, 0.2), right("6,455.13", 0.60)],
        [left("I lost my job in March and have been looking since.", 0.08, 0.8)],
    ) == [None, None]


def test_words_close_together_make_one_cell() -> None:
    words = [("Year", 0.70, 0.73), ("to", 0.735, 0.75), ("date", 0.755, 0.79), ("9", 0.9, 0.91)]
    assert [c.text for c in cells_from_words(words, SETTINGS.cell_gap)] == ["Year to date", "9"]


def test_the_sample_pay_stub_keeps_its_empty_bonus_cells(rendered: Rendered) -> None:
    data = rendered.read("daniel_reyes/pay_stub_2026-09-27.pdf")
    page = parse_pdf(data, 100).pages[0]
    add_layout(page, SETTINGS)
    shown = {line.text: line.layout for line in page.lines}
    assert shown["Bonus 105.57 2,002.40"] == "Bonus |  |  | 105.57 | 2,002.40"
    assert shown["Regular 80.00 34.50 2,760.00 52,440.00"] == (
        "Regular | 80.00 | 34.50 | 2,760.00 | 52,440.00"
    )
    assert shown["Employee: Daniel Reyes"] is None


def test_ocr_words_keep_their_place_so_a_scanned_table_works_too() -> None:
    words = [
        Word(text, x, y * 40, 60, 20, 95.0, (1, 1, y))
        for y, cells in enumerate(
            [[("Date", 50), ("Out", 500), ("In", 800)], [("01/11", 50), ("900", 800)]], start=1
        )
        for text, x in cells
    ]
    lines = to_ocr_lines(lines_from_words(words), (1000, 200))
    rows = [cells_from_words(line.words, SETTINGS.cell_gap) for line in lines]
    assert layout_rows(rows, SETTINGS) == ["Date | Out | In", "01/11 |  | 900"]


@pytest.mark.parametrize(
    "name",
    [
        "daniel_reyes/pay_stub_2026-09-27.pdf",
        "daniel_reyes/bank_statement_2026-09.pdf",
        "daniel_reyes/w2_2025.pdf",
        "daniel_reyes/form_1040_2025.pdf",
        "angela_whitfield/bank_statement_2026-09.pdf",
        "angela_whitfield/mortgage_statement_2026-10.pdf",
    ],
)
def test_a_rebuilt_row_holds_exactly_the_words_of_its_line(rendered: Rendered, name: str) -> None:
    found = 0
    for page in parse_pdf(rendered.read(name), 72).pages:
        add_layout(page, SETTINGS)
        for line in page.lines:
            if line.layout is not None:
                found += 1
                assert line.layout.replace("|", " ").split() == line.text.split()
    assert found or "bank" not in name
