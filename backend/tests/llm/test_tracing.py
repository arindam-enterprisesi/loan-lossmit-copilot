"""LangSmith tracing: off by default, never leaks a key, and one named step per gateway call."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from app.llm import tracing
from app.llm.gateway import Gateway, GatewayError
from app.llm.types import AdapterResponse, ProviderCallError, ToolSpec

from .fakes import FakeAdapter, fake_config

SECRET = "lsv2_pt_not_a_real_key"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with tracing off and no LangSmith settings; the repo's .env is not read."""
    for name in (
        "LANGSMITH_TRACING",
        "LANGCHAIN_TRACING_V2",
        "LANGSMITH_API_KEY",
        "LANGSMITH_AGENT_ID",
        "LANGSMITH_AGENT_ENVIRONMENT",
        "LANGSMITH_PROJECT",
        "LANGCHAIN_PROJECT",
        "LANGCHAIN_SESSION",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(tracing, "load_provider_env", lambda *a, **k: None)


def test_tracing_is_off_by_default() -> None:
    assert tracing.tracing_enabled() is False


@pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", " on "])
def test_tracing_on_values(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", value)
    assert tracing.tracing_enabled() is True


@pytest.mark.parametrize("value", ["", "false", "0", "no", "off"])
def test_tracing_off_values(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", value)
    assert tracing.tracing_enabled() is False


def test_a_stale_legacy_flag_also_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    # LangChain still reads it, so the gateway's own spans must agree with it.
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    assert tracing.tracing_enabled() is True


def test_off_means_the_client_is_returned_untouched() -> None:
    client = object()
    assert tracing.wrap_client(client) is client


class FakeFeedback:
    def __init__(self, broken: bool = False) -> None:
        self.sent: list[dict[str, Any]] = []
        self.broken = broken

    def create_feedback(self, **kwargs: Any) -> None:
        if self.broken:
            raise ConnectionError("unreachable " + SECRET)
        self.sent.append(kwargs)


def traced_run(monkeypatch: pytest.MonkeyPatch, client: FakeFeedback) -> list[str]:
    """Tracing on, with ``langsmith.trace`` replaced so that nothing leaves the machine."""
    import langsmith

    opened: list[str] = []
    run = SimpleNamespace(id="run-1", trace_id="trace-1", address={"id": "a"}, client=client)

    @contextlib.contextmanager
    def trace(**kwargs: Any) -> Iterator[Any]:
        opened.append(kwargs["name"])
        yield run

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setattr(langsmith, "trace", trace)
    return opened


def test_off_means_work_is_not_traced_or_scored() -> None:
    with tracing.work_span("work.x", metadata={}) as work:
        work.score({"checks_removed": 1})  # no error, nothing sent


def test_scores_are_attached_to_the_works_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeFeedback()
    opened = traced_run(monkeypatch, client)

    with tracing.work_span("work.x", metadata={"case_id": "c"}) as work:
        work.score({"checks_removed": 2, "agent_failed": 0})

    assert opened == ["work.x"]
    assert [(s["key"], s["score"]) for s in client.sent] == [
        ("checks_removed", 2),
        ("agent_failed", 0),
    ]
    assert client.sent[0]["run_id"] == "run-1" and client.sent[0]["address"] == {"id": "a"}
    assert not {"comment", "value", "correction"} & set(client.sent[0])  # numbers only


def test_a_score_that_cannot_be_sent_never_reaches_the_work(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    traced_run(monkeypatch, FakeFeedback(broken=True))

    with tracing.work_span("work.x", metadata={}) as work:
        work.score({"checks_removed": 1})

    assert "ConnectionError" in caplog.text and SECRET not in caplog.text


def test_work_inside_untraced_is_neither_traced_nor_scored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeFeedback()
    opened = traced_run(monkeypatch, client)

    with tracing.untraced(), tracing.work_span("work.x", metadata={}) as work:
        work.score({"checks_removed": 1})

    assert opened == [] and client.sent == []


def test_off_means_the_span_does_nothing() -> None:
    with tracing.span("x", inputs={"a": 1}, metadata={}) as run:
        run.end(outputs={"b": 2})  # no error, nothing sent


def _fake_anthropic_client() -> Any:
    async def create(**_: Any) -> None: ...

    def stream(**_: Any) -> None: ...

    messages = SimpleNamespace(create=create, stream=stream, parse=create)
    return SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=messages))


def test_on_means_the_provider_calls_are_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    client = _fake_anthropic_client()
    original = client.messages.create

    wrapped = tracing.wrap_client(client)

    assert wrapped is client
    assert client.messages.create is not original


def test_configure_returns_false_while_off() -> None:
    assert tracing.configure_tracing() is False


def test_configure_drops_a_project_that_conflicts_with_the_agent_id(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", SECRET)
    monkeypatch.setenv("LANGSMITH_AGENT_ID", "mortgage")
    monkeypatch.setenv("LANGSMITH_AGENT_ENVIRONMENT", "local")
    monkeypatch.setenv("LANGSMITH_PROJECT", "some-project")
    monkeypatch.setenv("LANGCHAIN_SESSION", "some-session")

    with caplog.at_level(logging.INFO, logger="app.llm.tracing"):
        assert tracing.configure_tracing() is True

    import os

    assert "LANGSMITH_PROJECT" not in os.environ
    assert "LANGCHAIN_SESSION" not in os.environ
    assert "some-project" not in caplog.text  # names are logged, values are not


def test_configure_keeps_a_project_when_there_is_no_agent_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_PROJECT", "some-project")
    tracing.configure_tracing()

    import os

    assert os.environ["LANGSMITH_PROJECT"] == "some-project"


def test_configure_warns_about_what_is_missing_and_never_prints_the_key(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", SECRET)

    with caplog.at_level(logging.INFO, logger="app.llm.tracing"):
        tracing.configure_tracing()

    assert "LANGSMITH_AGENT_ID" in caplog.text
    assert "LANGSMITH_AGENT_ENVIRONMENT" in caplog.text
    assert SECRET not in caplog.text


def test_configure_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> None:
        raise RuntimeError("langsmith broke")

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setattr(tracing, "_forget_cached_env", boom)
    assert tracing.configure_tracing() is False


# ---- the gateway: one named step per call ----


class Answer(BaseModel):
    echo: str


class Recorded:
    """Stands in for ``tracing.span``: remembers what each step was given and what it ended with."""

    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []

    @contextlib.contextmanager
    def span(self, name: str, *, inputs: dict[str, Any], metadata: dict[str, Any]) -> Iterator[Any]:
        step: dict[str, Any] = {
            "name": name,
            "inputs": inputs,
            "metadata": metadata,
            "outputs": None,
        }
        self.steps.append(step)

        def end(*, outputs: dict[str, Any]) -> None:
            step["outputs"] = outputs

        yield SimpleNamespace(end=end)


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> Recorded:
    recorder = Recorded()
    monkeypatch.setattr(tracing, "span", recorder.span)
    return recorder


@pytest.fixture
def gateway_dir(tmp_path: Path) -> Path:
    (tmp_path / "echo@1.md").write_text(
        "---\ndescription: test\n---\n## system\nBe exact.\n## user\nEcho {{word}}.\n",
        encoding="utf-8",
    )
    return tmp_path


async def test_run_is_one_named_step_with_its_result_and_tokens(
    recorded: Recorded, gateway_dir: Path
) -> None:
    adapter = FakeAdapter(
        [AdapterResponse(text='{"echo": "loan"}', input_tokens=11, output_tokens=4)]
    )
    gateway = Gateway({"fake": adapter}, fake_config(), gateway_dir)

    await gateway.run("smoke", "echo@1", {"word": "loan"}, Answer)

    (step,) = recorded.steps
    assert step["name"] == "llm.smoke"
    assert step["metadata"] == {"task": "smoke", "prompt_id": "echo@1"}
    assert step["inputs"] == {"prompt_id": "echo@1", "variables": {"word": "loan"}}
    assert step["outputs"] == {
        "output": {"echo": "loan"},
        "provider": "fake",
        "model": "fake-model",
        "attempts": 1,
        "input_tokens": 11,
        "output_tokens": 4,
    }


async def test_a_failed_run_ends_no_outputs_and_still_raises(
    recorded: Recorded, gateway_dir: Path
) -> None:
    class Failing(FakeAdapter):
        async def complete(self, request: Any) -> AdapterResponse:
            raise ProviderCallError("fake", "boom")

    gateway = Gateway({"fake": Failing([])}, fake_config(), gateway_dir)

    with pytest.raises(GatewayError):
        await gateway.run("smoke", "echo@1", {"word": "loan"}, Answer)

    (step,) = recorded.steps
    assert step["outputs"] is None


async def test_step_is_one_named_step_with_tool_names_only(
    recorded: Recorded, gateway_dir: Path
) -> None:
    adapter = FakeAdapter([AdapterResponse(text="done", input_tokens=3, output_tokens=2)])
    gateway = Gateway({"fake": adapter}, fake_config(), gateway_dir)
    tool = ToolSpec(name="lookup", description="d", input_schema={"type": "object"})

    await gateway.step("smoke", "echo@1", {"word": "loan"}, [tool])

    (step,) = recorded.steps
    assert step["name"] == "llm.smoke.step"
    assert step["inputs"]["tools"] == ["lookup"]
    assert step["outputs"]["tools_called"] == []
    assert (step["outputs"]["input_tokens"], step["outputs"]["output_tokens"]) == (3, 2)


def test_nothing_inside_untraced_is_traced(monkeypatch: pytest.MonkeyPatch) -> None:
    from langsmith import utils

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    utils.get_env_var.cache_clear()  # type: ignore[attr-defined]
    try:
        assert utils.tracing_is_enabled()
        with tracing.untraced():
            assert not utils.tracing_is_enabled()
    finally:
        monkeypatch.delenv("LANGSMITH_TRACING")
        utils.get_env_var.cache_clear()  # type: ignore[attr-defined]
