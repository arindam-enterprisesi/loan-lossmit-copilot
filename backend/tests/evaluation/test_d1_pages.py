"""The page test: the pages it makes and how it counts. No model is called."""

from app.evaluation.d1_pages import (
    Page,
    build_harder_pages,
    build_pages,
    evaluate,
    load_settings,
    questions_for,
    sharpness,
)
from app.llm.decider import DeciderError


def test_twenty_balanced_pages_and_blur_lowers_sharpness() -> None:
    pages = build_pages(load_settings())
    assert len(pages) == 20
    assert len({p.name for p in pages}) == 20
    assert sum(p.signed for p in pages) == 10
    assert sum(p.clear for p in pages) == 10
    clear = [sharpness(p.jpeg) for p in pages if p.clear]
    blurred = [sharpness(p.jpeg) for p in pages if not p.clear]
    assert max(blurred) < min(clear)


def test_counts_right_answers_and_reports_failures() -> None:
    jpeg = build_pages(load_settings())[0].jpeg
    pages = [Page("a", True, True, jpeg), Page("b", False, True, jpeg), Page("c", True, True, jpeg)]

    def call(page: Page):  # type: ignore[no-untyped-def]
        if page.name == "c":
            raise DeciderError("HTTP 429")
        return {"signed": {"noul": 0.9}, "clear": {"noul": 0.8}}, 10

    report = evaluate(pages, call)
    assert "Signature right: 1 of 2" in report
    assert "Clarity right: 2 of 2" in report
    assert "Input tokens: 20" in report
    assert "Failed: c: HTTP 429" in report


def test_harder_pages_ask_only_about_the_signature() -> None:
    pages = build_harder_pages(load_settings())
    assert len({p.name for p in pages}) == 30
    assert sum(p.signed for p in pages) == 15
    assert all(not p.signed for p in pages if p.kind.startswith(("typed", "empty")))
    assert all(list(questions_for(p)) == ["signed"] for p in pages)

    report = evaluate(pages[:6], lambda page: ({"signed": {"noul": 0.9}}, 1))
    assert "Signature right: 3 of 6" in report
    assert "Clarity" not in report
    assert "typed_scan: 0 of 1, p 0.90 to 0.90" in report
