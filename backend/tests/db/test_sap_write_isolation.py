"""Only ``app.services.sap_sync`` writes to schema ``sap`` (the replicated SAP tables).

The SAP rows are the official copy of another system's records. Nothing else in the app may insert,
update or delete them, and nothing else may even import the models that describe them, so an AI
agent or a service cannot overwrite a SAP value by accident. Same idea as
``tests/llm/test_provider_isolation.py``: the rule is enforced by reading the source.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"

# Where schema ``sap`` may be touched: the sync package, the models that describe the tables, the
# base class they sit on, the spec reader they are built from, and the migrations that create them.
ALLOWED = (
    "services/sap_sync/",
    "db/models/sap_",
    "db/models/_sap.py",
    "db/models/__init__.py",
    "db/base.py",
    "db/sap_spec.py",
    "db/migrations/",
)
WRITE_SQL = re.compile(
    r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?)\s+(?:ONLY\s+)?\"?sap\"?\.",
    re.IGNORECASE,
)


def _python_files() -> list[tuple[str, ast.AST]]:
    files = []
    for path in sorted(APP.rglob("*.py")):
        relative = path.relative_to(APP).as_posix()
        if relative.startswith(ALLOWED):
            continue
        files.append((relative, ast.parse(path.read_text(encoding="utf-8"))))
    return files


def test_nothing_outside_the_sync_package_imports_the_sap_models() -> None:
    offenders = []
    for relative, tree in _python_files():
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(f"{node.module}.{a.name}" for a in node.names)]
                names += [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            if any("models.sap_" in n or n.endswith("SapBase") or n == "SapBase" for n in names):
                offenders.append(relative)
    assert offenders == [], f"only app/services/sap_sync may use the SAP models: {offenders}"


def test_nothing_outside_the_sync_package_writes_to_schema_sap_in_sql() -> None:
    offenders = []
    for relative, tree in _python_files():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and WRITE_SQL.search(node.value)
            ):
                offenders.append(relative)
    assert offenders == [], f"only app/services/sap_sync may write to schema sap: {offenders}"


def test_the_check_would_catch_a_write() -> None:
    """The pattern itself: it finds writes and leaves reads and look-alikes alone."""
    assert WRITE_SQL.search("INSERT INTO sap.vdarl (ranl) VALUES (:r)")
    assert WRITE_SQL.search("update sap.but000 set name_last = 'x'")
    assert WRITE_SQL.search('DELETE FROM "sap".vdarl')
    assert not WRITE_SQL.search("SELECT * FROM sap.vdarl")
    assert not WRITE_SQL.search("INSERT INTO loans (display_ref) VALUES ('sap.vdarl')")
    assert not WRITE_SQL.search("Not SAP loan transactions: those are sap.vdbepp")
