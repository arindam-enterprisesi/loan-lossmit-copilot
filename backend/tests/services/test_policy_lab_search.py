"""Findings, the candidate search and the export."""

from datetime import date
from decimal import Decimal

import pytest

from app.services.credit_policy import get_pack
from app.services.policy_lab import (
    analysis,
    csv_data,
    documents,
    engine,
    export,
    optimiser,
    synthetic,
)
from app.services.policy_lab.settings import get_settings
from app.services.policy_lab.variants import Change

ON = date(2026, 12, 8)


@pytest.fixture(scope="module")
def comparison() -> engine.Comparison:
    records = csv_data.read_csv(synthetic.generate(get_pack()).encode(), get_pack())["records"]
    settings = get_settings()
    keys = ("unsecured_net_multiple", "score_elevated_from", "dsr_exception_above",
            "residual_income_min")  # fmt: skip
    narrow = settings.model_copy(
        update={"search": {k: settings.search[k] for k in keys}, "search_pairs": 4}
    )
    return engine.Comparison(get_pack(), records, narrow)


def test_findings_are_computed_and_numbered(comparison: engine.Comparison) -> None:
    result = analysis.analyse(comparison, ON)
    findings = result["findings"]
    assert [f["id"] for f in findings[:3]] == ["F-01", "F-02", "F-03"]
    assert {"reason", "only_reason", "near_miss", "past_decision", "lent_outside"} <= {
        f["kind"] for f in findings
    }
    only = next(f for f in findings if f["kind"] == "only_reason")
    rule = only["rule_ids"][0]
    assert only["count"] == sum(1 for r in comparison.rows if r.reasons == (rule,))
    unused = [n for n in result["consistency"] if n["kind"] == "unused"]
    assert len(unused) == 5


def test_the_search_keeps_only_candidates_inside_every_guard(
    comparison: engine.Comparison,
) -> None:
    result = optimiser.search(comparison, ON)
    passing = [c for c in result["candidates"] if c["passes"]]
    failing = [c for c in result["candidates"] if not c["passes"]]
    assert passing and failing
    for candidate in passing:
        assert all(g["state"] in engine.PASSING for g in candidate["guards"])
        assert candidate["newly_within"] > candidate["no_longer_within"]
    # Found on the earlier months, then checked on the last twelve.
    assert result["periods"]["cut"] == "2024-11-30"
    assert result["periods"]["searched"] > result["periods"]["checked"] > 2000
    for candidate in result["candidates"]:
        assert candidate["later"]["applications"] == result["periods"]["checked"]
        for change in candidate["changes"]:
            assert change["class"] not in ("mandatory", "not_in_lab")
            raised = Decimal(change["to"]) > Decimal(change["from"])
            looser_is_up = get_settings().search[change["key"]].loosen == "up"
            assert change["direction"] == ("looser" if raised == looser_is_up else "tighter")
            if change["key"] == "residual_income_min":
                assert Decimal(change["to"]) > Decimal(change["from"])  # only ever tightened


def test_the_document_reader_is_told_each_values_unit() -> None:
    keys = documents.executable_keys(get_pack(), ON)
    assert keys["stress_add_on"].endswith("[unit: percent]")
    assert keys["dsr_exception_above"].endswith("[unit: ratio]")


def test_a_change_not_accepted_before_is_marked(comparison: engine.Comparison) -> None:
    first = optimiser.search(comparison, ON)["candidates"][0]
    refused = optimiser.signature(
        Change(c["parameter_id"], Decimal(c["to"])) for c in first["changes"]
    )
    again = optimiser.search(comparison, ON, {refused})["candidates"][0]
    assert again["not_accepted_before"]


def test_the_export_replaces_only_the_changed_lines() -> None:
    before = get_pack().content_hash
    result = export.export([Change("POL-DSR-EXCEPTION", Decimal("0.42"))], "PL-0003", ON)
    assert list(result["files"]) == ["base.yaml"]
    text = result["files"]["base.yaml"]
    assert 'value: "0.42"' in text and 'version: "2026-12-08.1"' in text
    assert "The PDF is never edited" in text  # comments are kept
    changed = [
        line
        for line in result["diff"].splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    assert changed == [
        '+version: "2026-12-08.1"',
        '+    value: "0.42"',
        '+    source: "v0.9 Appendix A; PL-0003"',
    ]
    assert get_pack().content_hash == before


def test_an_export_of_an_unknown_value_is_refused() -> None:
    with pytest.raises(export.ExportError):
        export.export([Change("NOPE", Decimal(1))], "PL-0001", ON)
