"""The process guide the staff Assistant explains from (app/agents/process_guide.yaml)."""

from __future__ import annotations

import re
from typing import get_args

from app.agents import chat
from app.llm.checks import decision_words, numbers_in
from app.llm.prompts import load_prompt


def test_every_topic_has_sections_that_are_complete() -> None:
    topics = get_args(chat.GuideTopic.model_fields["topic"].annotation)
    sections = chat.guide()
    assert {s["topic"] for s in sections.values()} == set(topics)
    for key, section in sections.items():
        assert re.fullmatch(r"GUIDE-[A-Z]+-[A-Z]+", key), key
        assert section["title"] and section["lines"], key
        assert section["source"].startswith("Process guide ")


def test_the_guide_holds_no_figures_and_no_decision_wording() -> None:
    for key, section in chat.guide().items():
        words = " ".join([key, section["title"], *section["lines"]])
        assert not numbers_in(words), key  # figures live in backend/config
        assert not decision_words(words), key


def test_a_process_answer_keeps_only_what_names_its_section() -> None:
    said = chat.plain_text(
        "**Loss mitigation**\n\nThe pipeline pauses. [GUIDE-LOSSMIT-STEPS]\n\n"
        "It may recommend several paths. A person signs off [GUIDE-LOSSMIT-STEPS]."
    )
    evidence = '{"id": "GUIDE-LOSSMIT-STEPS"}'
    assert chat.cleaned(said, evidence, cite_all=True) == (
        "Loss mitigation\n\nThe pipeline pauses [GUIDE-LOSSMIT-STEPS].\n\n"
        "A person signs off [GUIDE-LOSSMIT-STEPS]."
    )
    # Outside a process answer a sentence needs no section ID.
    assert chat.problems("There are cases to look at.", "") == []


def test_the_guides_own_words_pass_the_checks() -> None:
    for key, section in chat.guide().items():
        fetched = ("process_guide", {}, {"sections": [{"id": key}]})
        words = chat.guide_words(chat.Answer("", calls=[fetched]))
        assert words.count(f"[{key}]") >= len(section["lines"])
        assert chat.problems(words, f'"id": "{key}"', cite_all=True) == [], key


def test_a_background_paragraph_stays_marked_when_a_sentence_is_removed() -> None:
    said = "In general: a lender may wait 90 days. Forbearance pauses or lowers payments."
    assert chat.cleaned(said, "") == "In general: Forbearance pauses or lowers payments."


def test_the_chat_prompt_in_use_names_the_guide() -> None:
    prompt = load_prompt(chat.PROMPT)
    assert "process_guide" in prompt.system
    assert '"In general:"' in prompt.system
    assert chat.NOT_COVERED in prompt.system
