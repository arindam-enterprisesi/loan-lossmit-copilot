"""The scoring of the reader comparison. No model is called."""

from __future__ import annotations

from app.evaluation.reader_eval import _barbados_documents, read_lines, same, score_rows, signed


def test_values_compare_by_kind() -> None:
    assert same("amount", "3070.50", "3,070.50")
    assert same("date", "2026-10-02", "10/02/2026")
    assert same("date", "1990-05-01", "01/05/1990", day_first=True)
    assert same("text", "Daniel Reyes", "DANIEL REYES")
    assert same("amount", None, None)
    assert not same("text", "Daniel Reyes", "Daniel Reyes SSN XXX-XX-4821")
    assert signed("1,425.00", "-") == "-1,425.00"


def test_rows_count_whole_wrong_and_extra() -> None:
    kinds = {"description": "text", "current": "amount"}
    truth = [{"description": "Regular", "current": "2760.00"}]
    read = [
        {"description": "Gross Pay", "current": "9.00"},
        {"description": "Regular", "current": "2,760.00"},
    ]
    counts, misses = score_rows(truth, read, kinds, day_first=False)
    assert (counts["whole"], counts["rows"], counts["extra"]) == (1, 1, 1)
    assert len(misses) == 1


def test_the_barbados_documents_are_made_and_read() -> None:
    documents = _barbados_documents()
    assert {d.doc_type for d in documents} == {
        "job_letter",
        "national_id",
        "proof_of_address",
        "pay_stub",
        "bank_statement",
    }
    lines = read_lines(documents[0].data)
    assert any(documents[0].values["employee_name"] in line.text for line in lines)
