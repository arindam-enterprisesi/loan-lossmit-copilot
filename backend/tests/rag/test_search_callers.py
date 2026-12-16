"""Callers use ``retrieve()``, so meaning search reaches all of them: ``search()`` (keywords only)
is for ``app.rag`` itself.
"""

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
CALL = re.compile(r"store(?:\(\))?\.search\(")


def test_only_app_rag_calls_keyword_search() -> None:
    calling = {
        path.relative_to(APP).as_posix()
        for path in APP.rglob("*.py")
        if CALL.search(path.read_text(encoding="utf-8"))
    }
    assert {name for name in calling if not name.startswith("rag/")} == set()
