"""Client for a decision model that serves ``POST /v1/systemone``.

A decision model is sent a state and typed questions and returns probabilities, not text.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from typing import Any

import httpx


class DeciderError(RuntimeError):
    """The call failed or the reply was not the expected shape. Never holds request content."""


def ask(
    *,
    url: str,
    model: str,
    state: str,
    questions: Mapping[str, Mapping[str, Any]],
    key: str | None = None,
    jpegs: Sequence[bytes] = (),
    timeout: float = 3.0,
    transport: httpx.BaseTransport | None = None,
) -> tuple[dict[str, Any], int]:
    """Return ``(answers by question name, input tokens)``."""
    body: dict[str, Any] = {"model": model, "state": state, "questions": dict(questions)}
    if jpegs:
        body["images"] = [
            f"data:image/jpeg;base64,{base64.b64encode(j).decode('ascii')}" for j in jpegs
        ]
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            response = client.post(url, json=body, headers=headers)
            response.raise_for_status()
            reply = response.json()
        answers = dict(reply["answers"])
        if missing := set(questions) - set(answers):
            raise DeciderError(f"no answer for {sorted(missing)}")
        return answers, int(reply.get("usage", {}).get("input_tokens", 0))
    except httpx.HTTPStatusError as exc:
        raise DeciderError(f"HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise DeciderError(type(exc).__name__) from exc
