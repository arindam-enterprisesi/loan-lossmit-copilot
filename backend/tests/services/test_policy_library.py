"""The policy as the chat reads it: values written by code, each with an ID."""

from __future__ import annotations

from datetime import date

from app.llm.checks import decision_words
from app.services.credit_policy import MEANINGS, get_pack, library

TODAY = date(2026, 12, 7)


def _lines(entry_id: str) -> list[str]:
    return library(TODAY)[entry_id]["lines"]


def test_each_value_says_what_it_means_so_it_cannot_be_read_the_wrong_way_round() -> None:
    assert _lines("POL-DSR-MAX") == [
        "The highest debt service ratio is 45%. Above 45% it is prohibited."
    ]
    assert _lines("POL-DSR-EXCEPTION") == ["A debt service ratio above 40% needs an exception."]
    assert _lines("BB-17-ELEVATED")[0].endswith("A score below 600 is outside policy.")
    assert _lines("BB-03-MAX") == ["The largest loan is BBD 30,000. Larger needs an exception."]
    assert _lines("RS-01") == ["The yearly interest rate for low risk is 7.50%."]
    assert "6 times net monthly income" in _lines("POL-EXPOSURE")[0]


def test_every_value_in_the_pack_has_a_meaning_except_the_unset_fees() -> None:
    assert {p.key for p in get_pack().parameters} - set(MEANINGS) == {"fees"}
    assert _lines("RS-06") == ["fees: not set"]


def test_dated_values_say_when_they_apply_and_ended_ones_are_left_out() -> None:
    assert _lines("BB-13-2028")[0].endswith("Applies from 2028-01-01, to 2033-12-31.")
    assert "BB-13" not in library(date(2028, 6, 1))


def test_policy_quotes_leave_out_the_words_kept_off_screens() -> None:
    entries = library(TODAY)
    assert "v0.9 s8" in entries
    for entry in entries.values():
        assert decision_words(" ".join([entry["title"], *entry["lines"]])) == []
