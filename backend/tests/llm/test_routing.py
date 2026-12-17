"""Model routing: tiers change the model, and anything unclear takes the fallback tier."""

import json
import logging

import httpx
import pytest
from pydantic import BaseModel

from app.llm import routing
from app.llm.config import load_llm_config
from app.llm.gateway import Gateway
from app.llm.models import describe_model
from app.llm.routing import apply_tier, load_routing_config, route_question
from app.llm.types import AdapterResponse

from .fakes import FakeAdapter

SONNET = "global.anthropic.claude-sonnet-4-6"


def test_no_tier_and_an_unlisted_provider_change_nothing() -> None:
    bedrock = load_llm_config().for_task("whatif_analyst")
    gemini = load_llm_config().for_task("whatif_analyst", "gemini")
    assert apply_tier(bedrock, None) == bedrock
    assert apply_tier(gemini, "standard") == gemini


def test_a_tier_changes_the_model_and_keeps_the_other_settings() -> None:
    base = load_llm_config().for_task("whatif_analyst")
    standard = apply_tier(base, "standard")
    assert standard.model == SONNET
    assert (standard.max_tokens, standard.temperature) == (base.max_tokens, base.temperature)
    assert describe_model("whatif_analyst", tier="standard") == ("bedrock", SONNET)
    assert describe_model("whatif_analyst")[1] == base.model


class Said(BaseModel):
    answer: str


async def test_gateway_run_and_step_use_the_tier(tmp_path) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "echo@1.md").write_text(
        "---\ndescription: t\n---\n## system\nS\n## user\nU {{word}}\n", encoding="utf-8"
    )
    reply = AdapterResponse(text='{"answer": "x"}')
    adapter = FakeAdapter([reply, reply, reply], name="bedrock")
    gateway = Gateway({"bedrock": adapter}, load_llm_config(), tmp_path)

    plain = await gateway.run("whatif_analyst", "echo@1", {"word": "a"}, Said)
    strong = await gateway.run("whatif_analyst", "echo@1", {"word": "a"}, Said, tier="standard")
    step = await gateway.step("whatif_analyst", "echo@1", {"word": "a"}, [], tier="standard")

    assert plain.model != SONNET
    assert (strong.model, step.model) == (SONNET, SONNET)
    assert [r.model for r in adapter.requests] == [plain.model, SONNET, SONNET]


def _decider(light: float):  # type: ignore[no-untyped-def]
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        probabilities = {"light": light, "standard": 1 - light}
        return httpx.Response(200, json={"answers": {"size": {"probabilities": probabilities}}})

    return httpx.MockTransport(handler), seen


@pytest.mark.parametrize(
    ("light", "tier", "reason"),
    [(0.9, "light", "chosen"), (0.7, "light", "chosen"), (0.69, "standard", "not_light")],
)
def test_light_only_when_sure_enough(light: float, tier: str, reason: str) -> None:
    transport, seen = _decider(light)
    choice = route_question("How many cases?", transport=transport)
    assert (choice.tier, choice.reason, choice.light_probability) == (tier, reason, light)
    assert seen[0]["state"] == "Request:\nHow many cases?"
    assert seen[0]["model"] == "d1.3"


def test_the_earlier_exchange_goes_with_the_question() -> None:
    transport, seen = _decider(0.9)
    route_question("And those?", "Q: a A: b", transport=transport)
    assert seen[0]["state"] == "Earlier exchange:\nQ: a A: b\n\nRequest:\nAnd those?"


@pytest.mark.parametrize(
    "response",
    [httpx.Response(503), httpx.Response(200, json={"answers": {"size": {}}})],
)
def test_a_failed_call_gives_the_fallback_tier(response: httpx.Response) -> None:
    choice = route_question("x", transport=httpx.MockTransport(lambda request: response))
    assert (choice.tier, choice.reason, choice.light_probability) == ("standard", "failed", None)


def test_the_question_is_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="app.llm.routing"):
        route_question("Angela Whitfield arrears", transport=_decider(0.9)[0])
    assert "Angela" not in caplog.text
    assert '"tier": "light"' in caplog.text


def test_the_setting_overrides_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    assert load_routing_config().enabled is False

    class Settings:
        model_routing: bool | None = True

    monkeypatch.setattr(routing, "get_settings", lambda: Settings())
    assert routing.routing_enabled() is True
    Settings.model_routing = None
    assert routing.routing_enabled() is False
