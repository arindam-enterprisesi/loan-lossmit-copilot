"""The "Use model routing" choice reaches the job, and the job runs with it."""

import uuid
from typing import Any

import pytest

from app import worker
from app.llm.routing import routing_args, routing_audit, routing_enabled, routing_wanted
from app.main import app

RUNS = {
    "runUnderwritingReport",
    "rerunUnderwritingAgent",
    "runLmRecommendation",
    "rerunLmAgent",
    "startLmPipeline",
    "draftCreditMemo",
}
BODIES = {"askChat", "askGuideline", "askPolicyLab"}


def test_no_choice_adds_nothing_to_a_job_or_its_audit_entry() -> None:
    assert (routing_args(None), routing_audit(None), routing_wanted(None)) == ((), {}, None)
    assert [routing_wanted(*routing_args(v)) for v in (True, False)] == [True, False]


def test_every_model_request_takes_the_choice() -> None:
    schema = app.openapi()
    found = set()
    for item in schema["paths"].values():
        for operation in item.values():
            name = operation.get("operationId")
            if any(p["name"] == "use_model_routing" for p in operation.get("parameters", [])):
                found.add(name)
            body = operation.get("requestBody", {}).get("content", {}).get("application/json")
            if body and "$ref" in body["schema"]:
                model = schema["components"]["schemas"][body["schema"]["$ref"].split("/")[-1]]
                if "use_model_routing" in model.get("properties", {}):
                    found.add(name)
    assert found == RUNS | BODIES


@pytest.mark.parametrize(("argument", "expected"), [(None, False), ("on", True), ("off", False)])
async def test_the_worker_runs_a_job_with_its_choice(
    monkeypatch: pytest.MonkeyPatch, argument: str | None, expected: bool
) -> None:
    seen: list[bool] = []

    async def job(*args: Any, **kwargs: Any) -> None:
        seen.append(routing_enabled())

    for name in ("run_agents_job", "run_pipeline_job_lm", "run_recommendation_job"):
        monkeypatch.setattr(worker, name, job)
    ctx = {"session_factory": object()}
    ids = str(uuid.uuid4()), str(uuid.uuid4())
    await worker.run_agents(ctx, *ids, "lm", None, argument)
    await worker.run_lm_pipeline(ctx, *ids, argument)
    await worker.run_recommendation_rules(ctx, *ids, argument)
    assert seen == [expected] * 3
