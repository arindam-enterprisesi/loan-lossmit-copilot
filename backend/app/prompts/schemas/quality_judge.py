"""What the quality judge must return for one criterion."""

from __future__ import annotations

from app.prompts.schemas.fields import Schema


class JudgeVerdict(Schema):
    reason: str  # first, so the grade follows from it
    passed: bool
