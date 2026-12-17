"""The decision model client, against a fake transport."""

import json

import httpx
import pytest

from app.llm.decider import DeciderError, ask

QUESTIONS = {"signed": {"type": "noul", "instructions": "Is it signed?"}}


def _ask(handler, **extra):  # type: ignore[no-untyped-def]
    return ask(
        url="http://decider.test/v1/systemone",
        model="m",
        state="a page",
        questions=QUESTIONS,
        transport=httpx.MockTransport(handler),
        **extra,
    )


def test_sends_model_key_and_image_and_reads_answers() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content), auth=request.headers["authorization"])
        return httpx.Response(
            200,
            json={"answers": {"signed": {"noul": 0.9}}, "usage": {"input_tokens": 12}},
        )

    answers, tokens = _ask(handler, key="k", jpegs=[b"abc"])
    assert (answers["signed"]["noul"], tokens) == (0.9, 12)
    assert seen["model"] == "m"
    assert seen["auth"] == "Bearer k"
    assert seen["images"] == ["data:image/jpeg;base64,YWJj"]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(429),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"answers": {}}),
        httpx.Response(200, json=[]),
    ],
)
def test_bad_replies_raise(response: httpx.Response) -> None:
    with pytest.raises(DeciderError):
        _ask(lambda request: response)
