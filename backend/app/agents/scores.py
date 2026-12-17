"""What the code checks found, as numbers for the live charts and alerts.

Every unit of work reports the same four scores, and a lower number is better:

* ``checks_removed``      sentences or items the checks removed or flagged
* ``decision_wording``    of those, the ones with decision wording (CLAUDE.md rule 3)
* ``unverified_figures``  of those, the ones with a figure the model was not given
* ``agent_failed``        1 if a model step did not complete, else 0

Only counts are worked out here: no sentence, finding or document text leaves with a score.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

# The reasons the checks give are written in several places; these are their two families.
_DECISION = re.compile(r"decision wording")
_FIGURE = re.compile(
    r"unverified figure|unmatched figure|a figure (that was not|is not)|cites a figure no"
)
NOT_WRITTEN = "not_written"  # a draft check: the drafter gave nothing for a section


def from_reasons(reasons: Iterable[str], *, failed: bool = False) -> dict[str, int]:
    """The four scores from the reasons the checks gave, one reason per thing found."""
    words = [r.lower().replace("_", " ") for r in reasons]
    return {
        "checks_removed": len(words),
        "decision_wording": sum(1 for r in words if _DECISION.search(r)),
        "unverified_figures": sum(1 for r in words if _FIGURE.search(r)),
        "agent_failed": int(failed),
    }


def report_scores(guardrails: Mapping[str, Any]) -> dict[str, int]:
    """For an agent report: what was removed from the writing and from the research."""
    research = guardrails.get("research") or {}
    removed = [*(guardrails.get("removed") or []), *(research.get("removed") or [])]
    return from_reasons(
        (str(item.get("reason", "")) for item in removed),
        failed=bool(guardrails.get("agents_failed")),
    )


def draft_scores(check_results: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """For a case draft: what the checks recorded, including what a second writing put right."""
    checks = [str(item.get("check", "")) for item in check_results]
    return from_reasons((c for c in checks if c != NOT_WRITTEN), failed=NOT_WRITTEN in checks)
