"""Output of the communications drafter (Feature Design 9.5): the free sections only.

Code writes every other section, and checks every word of these before a person sees them.
"""

from __future__ import annotations

from app.prompts.schemas.fields import Schema


class DraftSectionText(Schema):
    id: str  # the section ID as it was asked for
    text: str


class DraftSections(Schema):
    sections: list[DraftSectionText]
