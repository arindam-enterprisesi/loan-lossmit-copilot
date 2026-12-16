"""get_model maps llm.yaml onto each LangChain chat model. No network: init_chat_model is faked."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel

from app.llm import models
from app.llm.config import ConfigError
from app.llm.models import (
    describe_model,
    get_model,
    model_override,
    render_prompt,
    set_model_override,
)
from app.llm.prompts import PromptError

CONFIG = """
version: test
label: illustrative
default_provider: bedrock
max_tokens: 1000
providers:
  bedrock: {model: global.anthropic.claude-sonnet-4-6, temperature: null, options: {effort: medium}}
  anthropic: {model: claude-opus-5-5, temperature: null, options: {effort: medium}}
  gemini: {model: gemini-flash-latest, temperature: 0, options: {thinking_budget: 0}}
  openai: {model: gpt-test, temperature: null, options: {reasoning_effort: low}}
tasks:
  plain: {}
  small:
    max_tokens: 200
    options: {effort: high}
  haiku:
    model: global.anthropic.claude-haiku-4-5-20251001-v1:0
  warm_gemini:
    provider: gemini
    temperature: 0.4
"""


class Captured:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def __call__(self, *args: Any, **kwargs: Any) -> str:
        self.calls.append((args, kwargs))
        return "model"

    @property
    def model(self) -> str:
        return str(self.calls[-1][0][0])

    @property
    def kwargs(self) -> dict[str, Any]:
        return self.calls[-1][1]


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Captured:
    config = tmp_path / "llm.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    monkeypatch.setenv("LLM_CONFIG_PATH", str(config))
    for var in ("AWS_REGION", "AWS_DEFAULT_REGION", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    fake = Captured()
    monkeypatch.setattr(models, "init_chat_model", fake)
    set_model_override(None)
    return fake


def test_bedrock_uses_converse_with_region_max_tokens_and_effort(captured: Captured) -> None:
    get_model("plain")
    assert captured.model == "global.anthropic.claude-sonnet-4-6"
    assert captured.kwargs == {
        "model_provider": "bedrock_converse",
        "region_name": "eu-west-1",
        "max_tokens": 1000,
        "additional_model_request_fields": {"output_config": {"effort": "medium"}},
    }


def test_task_options_and_max_tokens_win(captured: Captured) -> None:
    get_model("small")
    assert captured.kwargs["max_tokens"] == 200
    assert captured.kwargs["additional_model_request_fields"] == {
        "output_config": {"effort": "high"}
    }


def test_temperature_none_is_never_sent(captured: Captured) -> None:
    for provider in ("bedrock", "anthropic"):
        get_model("plain", provider)
        assert "temperature" not in captured.kwargs


def test_haiku_gets_no_effort(captured: Captured) -> None:
    get_model("haiku")
    assert captured.model == "global.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert "additional_model_request_fields" not in captured.kwargs


def test_region_falls_back_to_aws_default_region(
    captured: Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AWS_REGION")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")
    get_model("plain")
    assert captured.kwargs["region_name"] == "us-east-2"


def test_missing_region_is_a_clear_error(
    captured: Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AWS_REGION")
    with pytest.raises(ConfigError, match="AWS_REGION is not set"):
        get_model("plain")
    assert captured.calls == []


def test_anthropic_maps_effort_and_max_tokens(captured: Captured) -> None:
    get_model("plain", "anthropic")
    assert captured.model == "claude-opus-5-5"
    assert captured.kwargs == {
        "model_provider": "anthropic",
        "max_tokens": 1000,
        "effort": "medium",
    }


def test_gemini_maps_thinking_budget_and_temperature(
    captured: Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    get_model("plain", "gemini")
    assert captured.model == "gemini-flash-latest"
    assert captured.kwargs == {
        "model_provider": "google_genai",
        "max_output_tokens": 1000,
        "temperature": 0.0,
        "thinking_budget": 0,
    }


def test_gemini_without_a_key_is_a_clear_error(captured: Captured) -> None:
    with pytest.raises(ConfigError, match="GOOGLE_API_KEY"):
        get_model("plain", "gemini")


def test_openai_maps_reasoning_effort_and_sends_no_temperature(
    captured: Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    get_model("plain", "openai")
    assert captured.kwargs == {
        "model_provider": "openai",
        "max_tokens": 1000,
        "reasoning_effort": "low",
    }


def test_openai_without_a_key_is_a_clear_error(captured: Captured) -> None:
    with pytest.raises(ConfigError, match="OPENAI_API_KEY"):
        get_model("plain", "openai")


def test_provider_override_uses_that_providers_default_model(
    captured: Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    get_model("haiku", "anthropic")  # the task's Bedrock model must not follow it
    assert captured.model == "claude-opus-5-5"


def test_task_temperature_is_sent_on_its_own_provider(
    captured: Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    get_model("warm_gemini")
    assert captured.kwargs["temperature"] == 0.4


def test_unknown_provider_is_a_config_error(captured: Captured) -> None:
    with pytest.raises(ConfigError, match="not configured"):
        get_model("plain", "nope")


def test_describe_model_names_provider_and_model_without_building_one(captured: Captured) -> None:
    assert describe_model("plain") == ("bedrock", "global.anthropic.claude-sonnet-4-6")
    assert describe_model("plain", "openai") == ("openai", "gpt-test")
    assert captured.calls == []


def test_render_prompt_splits_system_and_user() -> None:
    system, user = render_prompt("smoke@1", {"word": "mortgage"})
    assert "mortgage" in user
    assert system


def test_render_prompt_is_strict() -> None:
    with pytest.raises(PromptError, match="missing variables"):
        render_prompt("smoke@1", {})
    with pytest.raises(PromptError, match="unused variables"):
        render_prompt("smoke@1", {"word": "x", "extra": "y"})
    with pytest.raises(PromptError, match="not found"):
        render_prompt("no-such-prompt@1", {})


class _Stub:
    pass


def test_override_replaces_get_model_and_is_restored(captured: Captured) -> None:
    seen: list[tuple[str, str | None]] = []
    stub: Any = _Stub()

    def factory(task: str, provider: str | None) -> BaseChatModel:
        seen.append((task, provider))
        return stub  # type: ignore[no-any-return]

    with model_override(factory):
        assert get_model("plain", "gemini") is stub
        assert get_model("small") is stub
    assert seen == [("plain", "gemini"), ("small", None)]
    assert captured.calls == []  # nothing real was built
    get_model("plain")
    assert len(captured.calls) == 1  # restored


def test_set_model_override_can_be_cleared(captured: Captured) -> None:
    stub: Any = _Stub()
    set_model_override(lambda task, provider: stub)
    try:
        assert get_model("plain") is stub
    finally:
        set_model_override(None)
    get_model("plain")
    assert len(captured.calls) == 1


def test_override_nests_and_restores_on_error(captured: Captured) -> None:
    outer: Any = _Stub()
    inner: Any = _Stub()
    with model_override(lambda task, provider: outer):
        with pytest.raises(RuntimeError), model_override(lambda task, provider: inner):
            assert get_model("plain") is inner
            raise RuntimeError
        assert get_model("plain") is outer
