"""The checks every case communication gets, in code (spec 002 FR-040 and FR-041), and the
templates they run over (research R14)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from app.agents.config import get_agents_config
from app.db.enums import DraftSectionKind, DraftType
from app.services.draft_checks import (
    CHANGED_FIXED_TEXT,
    DECISION_WORDING,
    HYPOTHETICAL,
    INTERNAL_ONLY,
    NOT_WRITTEN,
    OPTION_NAMED,
    PROMISE,
    TOO_LONG,
    UNMATCHED_DATE,
    UNMATCHED_FIGURE,
    DraftRules,
)
from app.services.draft_templates import (
    COMMUNICATIONS_PATH,
    TEMPLATES_DIR,
    DraftInputs,
    fingerprint,
    get_communications,
    load_communications,
    render,
)
from app.services.lm_pipeline_config import get_pipeline_config

COMMS = get_communications()
ITEM = (
    "Bank statements covering two months: 1 of 2 months of bank statements found for the "
    "account ending 3358. Missing: August 2026."
)
INPUTS = DraftInputs(
    values={"borrower_name": "Angela Whitfield", "case_ref": "LM-2001", "arrears": "5,160.00"},
    workings={"arrears": "3 x 1,720.00 = 5,160.00"},
    lists={"outstanding_items": [ITEM], "options": ["Loan modification: met"]},
)


def rules(kind: DraftType = DraftType.MISSING_DOCUMENT_REQUEST) -> DraftRules:
    template = COMMS.templates[kind].template
    pipeline = get_pipeline_config().config
    return DraftRules(
        template=template,
        config=COMMS.config,
        facts=render(template, INPUTS, COMMS.config).facts,
        extra_words=get_agents_config().extra_blocked_words,
        option_names=[n for names in pipeline.option_claims.names.values() for n in names],
        hypothetical_label=pipeline.hypothetical_label,
    )


def kinds(
    section: str, text: str, kind: DraftType = DraftType.MISSING_DOCUMENT_REQUEST
) -> set[str]:
    return {c.check for c in rules(kind).check(section, text)}


def test_a_plain_section_passes() -> None:
    text = "Please send the bank statement for August 2026. We have 1 of 2 months."
    assert kinds("why_needed", text) == set()


@pytest.mark.parametrize(
    ("text", "check"),
    [
        ("You are approved.", DECISION_WORDING),
        ("You may be eligible for help.", DECISION_WORDING),
        ("We can offer a plan.", DECISION_WORDING),
        ("This is guaranteed.", DECISION_WORDING),
        ("You are likely to keep your home.", PROMISE),
        ("Your payment will be reduced.", PROMISE),
        ("We will not foreclose.", PROMISE),
    ],
)
def test_blocked_and_promising_wording_is_caught(text: str, check: str) -> None:
    assert check in kinds("why_needed", text)


@pytest.mark.parametrize(
    ("text", "check"),
    [
        ("Send 3 statements.", UNMATCHED_FIGURE),
        ("Your arrears are 5,200.00.", UNMATCHED_FIGURE),
        ("Send the July 2026 statement.", UNMATCHED_DATE),
        ("Send it by 14 November 2026.", UNMATCHED_DATE),
        ("Send it by 2026-11-14.", UNMATCHED_DATE),
        ("Send it by November 14.", UNMATCHED_DATE),
    ],
)
def test_a_figure_or_date_that_matches_no_inserted_fact_is_caught(text: str, check: str) -> None:
    assert check in kinds("why_needed", text)


@pytest.mark.parametrize("text", ["The August 2026 statement.", "The statement for 2026-08."])
def test_a_date_code_inserted_may_be_repeated_in_either_form(text: str) -> None:
    assert kinds("why_needed", text) == set()


def test_a_changed_or_missing_fixed_section_is_caught() -> None:
    template = rules().template
    sections = render(template, INPUTS, COMMS.config).sections

    def fixed(found: list[dict[str, Any]]) -> list[tuple[str, str]]:
        checks = rules().check_all(found)
        return [(c.section, c.check) for c in checks if c.check == CHANGED_FIXED_TEXT]

    assert fixed(sections) == []

    changed = [
        {**s, "text": s["text"] + " Soon."} if s["id"] == "disclosures" else s for s in sections
    ]
    assert fixed(changed) == [("disclosures", CHANGED_FIXED_TEXT)]
    dropped = [s for s in sections if s["id"] != "purpose"]
    assert fixed(dropped) == [("purpose", CHANGED_FIXED_TEXT)]


@pytest.mark.parametrize(
    ("text", "check"),
    [
        ("Flag AL-W106 is open.", INTERNAL_ONLY),
        ("See sample-investor-a-v1.forbearance.1.", INTERNAL_ONLY),
        ("This is a priority item.", INTERNAL_ONLY),
        ("The investor needs it.", INTERNAL_ONLY),
        ("It is needed for a loan modification.", OPTION_NAMED),
        ("Ask about forbearance.", OPTION_NAMED),
        ("A short sale needs it.", OPTION_NAMED),
        ("In a hypothetical case it differs.", HYPOTHETICAL),
    ],
)
@pytest.mark.parametrize(
    ("kind", "section"),
    [
        (DraftType.MISSING_DOCUMENT_REQUEST, "why_needed"),
        (DraftType.BORROWER_STATUS_UPDATE, "next_steps"),
    ],
)
def test_a_borrower_facing_section_holds_nothing_internal_and_names_no_option(
    kind: DraftType, section: str, text: str, check: str
) -> None:
    assert check in kinds(section, text, kind)


def test_the_internal_summary_may_name_an_option() -> None:
    found = kinds("overview", "Loan modification: met.", DraftType.CASE_SUMMARY)
    assert OPTION_NAMED not in found and INTERNAL_ONLY not in found


@pytest.mark.parametrize("text", ["", "  ", "not available"])
def test_a_free_section_nobody_wrote_is_caught(text: str) -> None:
    assert kinds("why_needed", text) == {NOT_WRITTEN}


def test_a_free_section_has_a_length_limit() -> None:
    limit = rules().template.section("why_needed")
    assert limit is not None and limit.max_chars
    assert TOO_LONG in kinds("why_needed", "a" * (limit.max_chars + 1))
    assert kinds("why_needed", "a" * limit.max_chars) == set()


# --- the templates -------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(DraftType))
def test_every_template_passes_the_wording_checks(kind: DraftType) -> None:
    found = rules(kind)
    sections = render(found.template, INPUTS, COMMS.config).sections
    written = [s for s in sections if s["kind"] != DraftSectionKind.FREE.value]

    assert found.check_all(written) == []
    for s in found.template.sections:  # titles and fixed words, whatever their kind
        probe = rules().check("why_needed", f"{s.title}. {s.text or ''}")
        assert not [c for c in probe if c.check in {DECISION_WORDING, PROMISE}], s.id


def test_the_borrower_status_update_says_only_that_the_request_is_under_review() -> None:
    template = COMMS.templates[DraftType.BORROWER_STATUS_UPDATE].template
    status = template.section("status")

    assert status is not None and status.kind is DraftSectionKind.FIXED
    assert status.text == "Your request for mortgage assistance is under review."
    assert [s.id for s in template.sections if s.kind is DraftSectionKind.FREE] == ["next_steps"]


def test_code_builds_the_list_and_facts_and_leaves_free_sections_empty() -> None:
    template = COMMS.templates[DraftType.MISSING_DOCUMENT_REQUEST].template
    rendered = render(template, INPUTS, COMMS.config)
    by_id = {s["id"]: s for s in rendered.sections}

    assert by_id["greeting"]["text"] == "Dear Angela Whitfield,"
    assert by_id["outstanding"]["text"] == f"- {ITEM}"
    assert by_id["why_needed"]["text"] == "" and by_id["why_needed"]["max_chars"]
    # A borrower letter rests only on what is in it: no internal figure reaches the drafter.
    assert [f["ref"] for f in rendered.facts] == ["value.borrower_name", "list.outstanding_items.1"]


def test_a_value_nobody_holds_reads_not_available() -> None:
    template = COMMS.templates[DraftType.CASE_SUMMARY].template
    rendered = render(template, DraftInputs(), COMMS.config)
    by_id = {s["id"]: s["text"] for s in rendered.sections}

    assert "Arrears: not available" in by_id["snapshot"]
    assert by_id["options"] == "None listed."


def test_the_fingerprint_changes_when_something_in_the_draft_changes() -> None:
    loaded = COMMS.templates[DraftType.MISSING_DOCUMENT_REQUEST]

    def of(inputs: DraftInputs) -> str:
        return fingerprint(loaded, COMMS, render(loaded.template, inputs, COMMS.config))

    same = of(INPUTS)
    unused = DraftInputs(
        values={**INPUTS.values, "arrears": "0.00"}, workings=INPUTS.workings, lists=INPUTS.lists
    )
    changed = DraftInputs(values=INPUTS.values, lists={"outstanding_items": []})

    assert of(unused) == same  # the letter holds no arrears figure
    assert of(changed) != same


def _copied(tmp_path: Path, name: str, change: dict[str, Any]) -> Path:
    for file in TEMPLATES_DIR.glob("*.yaml"):
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
        if file.stem == name:
            data.update(change)
        (tmp_path / file.name).write_text(yaml.safe_dump(data), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    "section",
    [
        {"id": "a", "kind": "facts", "title": "A", "text": "{arrears}"},  # internal, to a borrower
        {"id": "a", "kind": "facts", "title": "A", "text": "{made_up}"},
        {"id": "a", "kind": "list", "title": "A", "source": "options"},
        {"id": "a", "kind": "fixed", "title": "A", "text": "{borrower_name}"},
        {"id": "a", "kind": "free", "title": "A", "instructions": "Write."},  # no limit
    ],
)
def test_a_template_that_could_not_be_used_safely_is_refused(
    tmp_path: Path, section: dict[str, Any]
) -> None:
    free = {"id": "b", "kind": "free", "title": "B", "instructions": "Write.", "max_chars": 10}
    directory = _copied(tmp_path, "missing_document_request", {"sections": [section, free]})

    with pytest.raises(ValidationError):
        load_communications(COMMUNICATIONS_PATH, directory)
