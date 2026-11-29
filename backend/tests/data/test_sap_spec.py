"""The SAP spec reader: the format of ``data/sap/spec/*.spec`` and the mistakes it refuses."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from app.db.sap_spec import SapTableSpec, load_all, parse_spec

SPEC_DIR = Path(__file__).resolve().parents[3] / "data" / "sap" / "spec"

GOOD = """\
# table: VDARL
# desc: Loans
# key: mandt ranl
# index: rdarnehm | hbkid hktid
MANDT|CLNT|3|Client
RANL|CHAR|13|Contract Number
RDARNEHM|CHAR|10|Business Partner Number
HBKID|CHAR|5|House bank
HKTID|CHAR|5|Account ID
BANTRAG|CURR|13|Capital applied for
DANTRAG|DATS|8|Entry date
TERF|TIMS|6|Time
"""


def test_a_spec_is_read_with_its_key_indexes_and_fields() -> None:
    spec = parse_spec(GOOD)
    assert (spec.name, spec.table_name, spec.description) == ("VDARL", "vdarl", "Loans")
    assert spec.key == ("mandt", "ranl")
    assert spec.indexes == (("rdarnehm",), ("hbkid", "hktid"))
    assert spec.columns[0] == ("mandt", "CLNT", 3)
    assert [f.name for f in spec.fields][-1] == "terf"
    assert spec.fields[1].description == "Contract Number"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda t: t.replace("RANL|CHAR|13", "MANDT|CHAR|13"), "duplicate fields"),
        (lambda t: t.replace("CURR|13", "FLTP|13"), "unknown SAP type"),
        (lambda t: t.replace("# key: mandt ranl", "# key: mandt nothere"), "not a field"),
        (lambda t: t.replace("# key: mandt ranl", ""), "needs a table name, a key"),
        (lambda t: t.replace("rdarnehm | hbkid hktid", "mandt"), "repeats the start"),
        (lambda t: t + "SYNCED_AT|DATS|8|clash\n", "reserved for loader bookkeeping"),
        (lambda t: t + "BROKEN\n", "expected NAME|TYPE|LENGTH"),
    ],
)
def test_a_bad_spec_is_refused(change: Callable[[str], str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_spec(change(GOOD))


def test_every_spec_file_in_the_repo_is_valid_and_matches_its_file_name() -> None:
    specs = load_all(SPEC_DIR)
    assert specs, "no SAP specs found"
    files = {p.stem for p in SPEC_DIR.glob("*.spec")}
    assert {s.table_name for s in specs.values()} == files


def test_sap_types_are_the_ones_the_data_model_uses() -> None:
    kinds = {f.sap_type for spec in load_all(SPEC_DIR).values() for f in spec.fields}
    assert kinds <= {"CLNT", "CHAR", "NUMC", "LANG", "CUKY", "DATS", "TIMS", "CURR", "DEC"}


def _spec(name: str) -> SapTableSpec:
    return load_all(SPEC_DIR)[name]


def test_sap_keys_keep_the_composite_keys_of_the_data_model() -> None:
    assert _spec("BUT000").key == ("client", "partner")
    assert _spec("ADRC").key == ("client", "addrnumber", "date_from", "nation")
