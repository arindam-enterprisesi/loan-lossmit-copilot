"""What an agent tool hands back besides text.

A tool is a plain ``@tool`` function (docs.langchain.com/oss/python/langchain/tools). It is
declared with ``response_format="content_and_artifact"`` and returns ``(text, ToolOutput)``: the
text is what the model reads, the ``ToolOutput`` is the artifact the middleware audits
(``app.agents.middleware``) and the code checks read (evidence refs, computed figures). The model
never sees the artifact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


class ToolError(Exception):
    """A tool could not do what was asked, for a reason the model may read and act on.

    The message goes back to the model as the tool's result, so it names what is wrong (never
    document text) and, where it can, what to ask for instead."""


@dataclass(frozen=True)
class ToolOutput:
    data: dict[str, Any] = field(default_factory=dict)  # the result as plain data, with workings
    summary: str = ""  # one line for the audit trail: IDs and figures, never document text
    evidence_refs: tuple[str, ...] = ()  # passage, calculation or rule IDs it came from
    numbers: frozenset[Decimal] = frozenset()  # figures it computed: they may be cited later
