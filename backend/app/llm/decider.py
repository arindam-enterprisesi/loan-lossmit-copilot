"""Client for a decision model that serves ``POST /v1/systemone``.

A decision model is sent a state and typed questions and returns probabilities, not text.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

# Answers worth asking again for: too many requests, or the service or its gateway is busy.
_BUSY = frozenset({429, 500, 502, 503, 504, 529})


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
    retries: int = 0,
    wait: float = 1.0,
) -> tuple[dict[str, Any], int]:
    """Return ``(answers by question name, input tokens)``.

    A busy or slow service is asked again up to ``retries`` times, ``wait`` seconds apart.
    """
    body: dict[str, Any] = {"model": model, "state": state, "questions": dict(questions)}
    if jpegs:
        body["images"] = [
            f"data:image/jpeg;base64,{base64.b64encode(j).decode('ascii')}" for j in jpegs
        ]
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            for left in range(retries, -1, -1):
                try:
                    response = client.post(url, json=body, headers=headers)
                    response.raise_for_status()
                    break
                except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                    busy = not isinstance(exc, httpx.HTTPStatusError) or (
                        exc.response.status_code in _BUSY
                    )
                    if not (busy and left):
                        raise
                    time.sleep(wait)
            reply = response.json()
        answers = dict(reply["answers"])
        if missing := set(questions) - set(answers):
            raise DeciderError(f"no answer for {sorted(missing)}")
        return answers, int(reply.get("usage", {}).get("input_tokens", 0))
    except httpx.HTTPStatusError as exc:
        raise DeciderError(f"HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise DeciderError(type(exc).__name__) from exc
