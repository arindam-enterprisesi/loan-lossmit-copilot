"""What the policy lab's model calls must return. No field holds a calculation of the model's."""

from __future__ import annotations

from typing import Literal

from app.prompts.schemas.fields import Schema
from app.prompts.schemas.hardship import Quoted


class AdvisedCandidate(Schema):
    candidate_id: str  # only an ID from the list it was given
    why: str
    check_first: list[str]
    finding_ids: list[str]


class Advice(Schema):
    suggestions: list[AdvisedCandidate]
    note: str


class Point(Schema):
    text: str
    metric_ids: list[str]


class Narrative(Schema):
    summary: str
    benefits: list[Point]
    risks: list[Point]


class NarrativeReview(Schema):
    problems: list[str]


class PolicyStatement(Quoted):
    """One rule read from a policy document."""

    parameter_key: str | None  # one of the keys listed in the prompt, or null
    # The number as the document means it (40% is 0.40), or "" when none is written. Not
    # nullable on purpose: offered null, the model left whole replies without their numbers.
    value: str
    condition: str | None
    exception: str | None
    suggested_class: Literal["mandatory", "configurable", "conditional", "exception_based"]
    certainty: Literal["high", "medium", "low"]


class PolicyStatements(Schema):
    statements: list[PolicyStatement]
