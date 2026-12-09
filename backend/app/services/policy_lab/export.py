"""An accepted change as new config files to download. Nothing is written to disk.

Only the ``value`` and ``source`` lines of the changed values and the ``version`` line of their
file are replaced, so comments and layout stay as they were.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from app.services.credit_policy import DEFAULT_PACK_DIR, FILES, PolicyFile
from app.services.policy_lab.variants import Change

ID_LINE = re.compile(r"^\s*-\s*id:\s*(\S+)\s*$")
VALUE_LINE = re.compile(r"^(\s*value:\s*).*?(\r?\n)?$")
SOURCE_LINE = re.compile(r'^(\s*source:\s*)"(.*)"(\r?\n)?$')
VERSION_LINE = re.compile(r'^version:\s*"(\d{4}-\d{2}-\d{2})\.(\d+)"(\r?\n)?$')

NOTES = (
    "Copy these files over backend/config/credit_policy and restart the API and the worker.",
    "Golden tests that assert an old value will fail until they are updated.",
    "The files are labelled illustrative, as before.",
)


class ExportError(ValueError):
    pass


def _rewrite(text: str, wanted: dict[str, str], tag: str, on: date) -> tuple[str, set[str]]:
    lines = text.splitlines(keepends=True)
    current: str | None = None
    done: set[str] = set()
    for number, line in enumerate(lines):
        if match := ID_LINE.match(line):
            current = match.group(1)
        elif current in wanted:
            if match := VALUE_LINE.match(line):
                lines[number] = f'{match.group(1)}"{wanted[current]}"{match.group(2) or ""}'
                done.add(current)
            elif match := SOURCE_LINE.match(line):
                lines[number] = f'{match.group(1)}"{match.group(2)}; {tag}"{match.group(3) or ""}'
    if done:
        for number, line in enumerate(lines):
            if match := VERSION_LINE.match(line):
                step = int(match.group(2)) + 1 if match.group(1) == on.isoformat() else 1
                lines[number] = f'version: "{on.isoformat()}.{step}"{match.group(3) or ""}'
                break
    return "".join(lines), done


def export(
    changes: Iterable[Change], tag: str, on: date, directory: Path | None = None
) -> dict[str, Any]:
    folder = directory or DEFAULT_PACK_DIR
    wanted = {c.parameter_id: f"{c.value:f}" for c in changes}
    files: dict[str, str] = {}
    diff: list[str] = []
    found: set[str] = set()
    for name in FILES:
        before = (folder / f"{name}.yaml").read_bytes().decode("utf-8").replace("\r\n", "\n")
        after, done = _rewrite(before, wanted, tag, on)
        if not done:
            continue
        loaded = PolicyFile.model_validate(yaml.safe_load(after))
        for p in loaded.parameters:
            if p.id in done and p.value != wanted[p.id]:
                raise ExportError(f"{p.id} could not be written to {name}.yaml.")
        found |= done
        files[f"{name}.yaml"] = after
        diff += difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/backend/config/credit_policy/{name}.yaml",
            tofile=f"b/backend/config/credit_policy/{name}.yaml",
        )
    if missing := set(wanted) - found:
        raise ExportError(f"Not found in the policy files: {', '.join(sorted(missing))}.")
    return {"files": files, "diff": "".join(diff), "notes": list(NOTES)}
