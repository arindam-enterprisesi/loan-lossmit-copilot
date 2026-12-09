"""Reader for the SAP table specs in ``data/sap/spec`` (one ``.spec`` file per SAP table).

A spec file is plain text, transcribed from the SAP FS-CML data model::

    # table: VDARL
    # desc: Loans (loan header / contract master)
    # key: mandt bukrs sarchiv ranl
    # index: rdarnehm | hbkid hktid
    MANDT|CLNT|3|Client
    RANL|CHAR|13|Contract Number

Field rows are ``NAME|SAP_TYPE|LENGTH|description``. ``key`` lists the primary key columns in key
order (SAP's composite keys are kept as they are, with no surrogate key). Each ``index`` line is one
index over the listed non-key join columns. Names are stored lower-cased, as the tables use them.
The spec feeds ``scripts/gen_sap_tables.py`` (models and migrations) and the schema tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# SAP dictionary type -> kind of column. CHAR-like types keep leading zeros, so they stay text.
TEXT_TYPES = {"CLNT", "CHAR", "NUMC", "LANG", "CUKY"}
DATE_TYPES = {"DATS"}
TIME_TYPES = {"TIMS"}
NUMBER_TYPES = {"CURR", "DEC"}
SAP_TYPES = TEXT_TYPES | DATE_TYPES | TIME_TYPES | NUMBER_TYPES

# Added to every SAP table: when the loader last copied the row, and a hash of the source row.
BOOKKEEPING_COLUMNS = ("synced_at", "source_hash")


@dataclass(frozen=True)
class SapField:
    name: str
    sap_type: str
    length: int
    description: str


@dataclass(frozen=True)
class SapTableSpec:
    name: str
    description: str
    key: tuple[str, ...]
    indexes: tuple[tuple[str, ...], ...]
    fields: tuple[SapField, ...]

    @property
    def table_name(self) -> str:
        return self.name.lower()

    @property
    def columns(self) -> tuple[tuple[str, str, int], ...]:
        """``(column, sap_type, length)`` for every field, in SAP order."""
        return tuple((f.name, f.sap_type, f.length) for f in self.fields)


def parse_spec(text: str, source: str = "<spec>") -> SapTableSpec:
    name = ""
    description = ""
    key: tuple[str, ...] = ()
    indexes: list[tuple[str, ...]] = []
    fields: list[SapField] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            head, _, value = line[1:].partition(":")
            head, value = head.strip(), value.strip()
            if head == "table":
                name = value.upper()
            elif head == "desc":
                description = value
            elif head == "key":
                key = tuple(value.lower().split())
            elif head == "index":
                indexes.extend(
                    tuple(part.lower().split()) for part in value.split("|") if part.strip()
                )
            continue
        parts = [part.strip() for part in line.split("|", 3)]
        if len(parts) < 3:
            raise ValueError(f"{source}:{number}: expected NAME|TYPE|LENGTH|description")
        field_name, sap_type, length = parts[0].lower(), parts[1].upper(), parts[2]
        if sap_type not in SAP_TYPES:
            raise ValueError(f"{source}:{number}: unknown SAP type {sap_type!r}")
        fields.append(
            SapField(field_name, sap_type, int(length), parts[3] if len(parts) > 3 else "")
        )
    spec = SapTableSpec(name, description, key, tuple(indexes), tuple(fields))
    _check(spec, source)
    return spec


def _check(spec: SapTableSpec, source: str) -> None:
    names = [f.name for f in spec.fields]
    if not spec.name or not names or not spec.key:
        raise ValueError(f"{source}: needs a table name, a key and at least one field")
    if len(set(names)) != len(names):
        duplicates = sorted({n for n in names if names.count(n) > 1})
        raise ValueError(f"{source}: duplicate fields {duplicates}")
    for column in (*spec.key, *(c for index in spec.indexes for c in index)):
        if column not in names:
            raise ValueError(f"{source}: {column!r} in the key or an index is not a field")
    for index in spec.indexes:
        if set(index) <= set(spec.key[: len(index)]):
            raise ValueError(f"{source}: index {index} repeats the start of the primary key")
    clash = set(names) & set(BOOKKEEPING_COLUMNS)
    if clash:
        raise ValueError(f"{source}: {sorted(clash)} are reserved for loader bookkeeping")


def load_spec(path: Path) -> SapTableSpec:
    return parse_spec(path.read_text(encoding="utf-8"), str(path))


def load_all(directory: Path) -> dict[str, SapTableSpec]:
    """Every spec in ``directory``, keyed by upper-case SAP table name."""
    specs = (load_spec(path) for path in sorted(directory.glob("*.spec")))
    return {spec.name: spec for spec in specs}
