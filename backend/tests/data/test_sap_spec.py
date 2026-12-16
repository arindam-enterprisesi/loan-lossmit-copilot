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


# Real fields per table in the SAP data model (the ``.INCLUDE`` marker rows are not fields).
FIELD_COUNTS = {
    "BUT000": 11,
    "BUT020": 4,
    "ADRC": 10,
    "BUT100": 4,
    "BUT0BK": 7,
    "BP001": 2,
    "BP1010": 2,
    "VDARL": 171,
    "VDGPO": 22,
    "VDZV": 26,
    "VZZKOKO": 81,
    "VZZKOPO": 112,
    "VZZKOPA": 20,
    "VDBOBEPP": 10,
    "VDBEPP": 182,
    "VDBEKI": 49,
    "VDBEPI": 157,
    "VDAUSZ": 61,
    "TZPA": 53,
    "TZPAB": 72,
    "TZC37": 21,
    "TZB0A": 42,
    "T001": 7,
    "SKA1": 5,
    "SKB1": 5,
    "T012": 5,
    "T012K": 6,
    "BKPF": 13,
    "BSEG": 16,
    "ACDOCA": 13,
}


def test_every_table_has_all_the_fields_the_data_model_lists() -> None:
    specs = load_all(SPEC_DIR)
    assert {name: len(spec.fields) for name, spec in specs.items()} == FIELD_COUNTS


def test_all_thirty_tables_of_the_catalog_are_specified() -> None:
    """The data model's catalog lists 30 tables (its README says 29): 6 loan and condition, 7
    business partner, 5 flows, 4 customizing and 8 finance."""
    assert len(FIELD_COUNTS) == 30
    assert set(load_all(SPEC_DIR)) == set(FIELD_COUNTS)


def test_finance_tables_are_keyed_as_the_data_model_says() -> None:
    assert _spec("BKPF").key == ("mandt", "bukrs", "belnr", "gjahr")
    assert _spec("BSEG").key == (*_spec("BKPF").key, "buzei")
    assert _spec("ACDOCA").key == ("rclnt", "rldnr", "rbukrs", "gjahr", "belnr", "docln")
    assert _spec("T012K").key == (*_spec("T012").key, "hktid")


def test_vdarl_keeps_all_four_key_parts_including_the_archiving_indicator() -> None:
    assert _spec("VDARL").key == ("mandt", "bukrs", "sarchiv", "ranl")
    assert _spec("VDGPO").key == ("mandt", "snumobj", "sobjekt", "partnr", "roletyp", "dtrans")


def test_flow_tables_are_keyed_as_the_data_model_says() -> None:
    assert _spec("VDBEPP").key == ("mandt", "bukrs", "ranl", "dtrans", "ttrans", "ntrans")
    # A drawing belongs to a planned disbursement flow record: the same key plus the drawing number.
    assert _spec("VDAUSZ").key == (*_spec("VDBEPP").key, "nverf")
    assert _spec("VDBEKI").key == ("mandt", "bukrs", "rbelkpfd")
    assert _spec("VDBEPI").key == (*_spec("VDBEKI").key, "rposnr")


def test_customizing_tables_are_keyed_by_product_type_status_and_flow_type() -> None:
    assert _spec("TZPA").key == ("mandt", "gsart")
    assert _spec("TZPAB").key == ("mandt", "bukrs", "gsart")  # the same product type per company
    assert _spec("TZC37").key == (*_spec("TZPAB").key, "statu")
    assert _spec("TZB0A").key == ("mandt", "rantyp", "sbewart")


def test_condition_items_carry_the_whole_header_key_so_a_version_is_never_ambiguous() -> None:
    header = set(_spec("VZZKOKO").key)  # mandt bukrs sanlf rkey1 dguel_kk nlfd_ang
    item = set(_spec("VZZKOPO").key)
    alternative = set(_spec("VZZKOPA").key)
    assert header <= item
    assert item | {"sformref", "svarname"} == alternative
    assert {"skoart", "dguel_kp", "nstufe"} <= item


def test_sap_keys_keep_the_composite_keys_of_the_data_model() -> None:
    assert _spec("BUT000").key == ("client", "partner")
    assert _spec("ADRC").key == ("client", "addrnumber", "date_from", "nation")
