"""The loss mitigation pipeline endpoints, and what the pipeline adds to older ones, agree with
contracts/openapi.yaml (task T017).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_args

import pytest
import yaml

from app.api.schemas.hardship import ConfirmationsOut
from app.api.schemas.lm_pipeline import (
    EventActorOut,
    EventItemOut,
    NextActionOut,
    PipelineAccepted,
    PipelineEventOut,
    PipelineEventPage,
    PipelineOut,
    StageOut,
    StageOutputOut,
)
from app.api.schemas.reports import LmRecommendationOut, SignOffOut
from app.db.enums import PipelineStage
from app.main import API_PREFIX, app
from app.services.case_stages import ActionKind, StageStatus

CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "openapi.yaml"
MODELS = (
    PipelineAccepted,
    PipelineOut,
    StageOut,
    StageOutputOut,
    NextActionOut,
    PipelineEventPage,
    PipelineEventOut,
    EventActorOut,
    EventItemOut,
)


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def operation(spec: dict[str, Any], path: str, method: str) -> dict[str, Any]:
    return spec["paths"][path][method]  # type: ignore[no-any-return]


def schema_of(response: dict[str, Any]) -> str:
    return str(response["content"]["application/json"]["schema"]["$ref"]).rsplit("/", 1)[-1]


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__name__)
def test_each_pipeline_shape_has_the_contracts_names_and_required_parts(
    spec: dict[str, Any], model: Any
) -> None:
    schema = spec["components"]["schemas"][model.__name__]
    assert set(model.model_fields) == set(schema["properties"])
    always = {n for n, f in model.model_fields.items() if f.is_required()}
    assert set(schema["required"]) == always


def test_the_stages_statuses_and_actions_are_the_contracts(spec: dict[str, Any]) -> None:
    schemas = spec["components"]["schemas"]
    assert schemas["PipelineStage"]["enum"] == [s.value for s in PipelineStage]
    assert set(schemas["StageOut"]["properties"]["status"]["enum"]) == set(get_args(StageStatus))
    assert set(schemas["NextActionOut"]["properties"]["kind"]["enum"]) == set(get_args(ActionKind))


@pytest.mark.parametrize(
    ("path", "method", "operation_id", "status", "schema"),
    [
        ("/cases/{case_id}/lm-pipeline", "post", "startLmPipeline", "202", "PipelineAccepted"),
        ("/cases/{case_id}/lm-pipeline", "get", "getLmPipeline", "200", "PipelineOut"),
        (
            "/cases/{case_id}/lm-pipeline/events",
            "get",
            "listLmPipelineEvents",
            "200",
            "PipelineEventPage",
        ),
    ],
)
def test_the_three_endpoints_are_in_the_contract_and_served(
    spec: dict[str, Any], path: str, method: str, operation_id: str, status: str, schema: str
) -> None:
    wanted = operation(spec, path, method)
    served = app.openapi()["paths"][API_PREFIX + path][method]
    assert wanted["operationId"] == served["operationId"] == operation_id
    assert schema_of(wanted["responses"][status]) == schema
    assert schema_of(served["responses"][status]) == schema


def test_the_event_page_takes_the_contracts_parameters(spec: dict[str, Any]) -> None:
    path = "/cases/{case_id}/lm-pipeline/events"
    wanted = {p["name"]: p["schema"] for p in operation(spec, path, "get")["parameters"]}
    served = app.openapi()["paths"][API_PREFIX + path]["get"]["parameters"]
    assert set(wanted) == {p["name"] for p in served} == {"case_id", "cursor", "limit"}
    limit = next(p["schema"] for p in served if p["name"] == "limit")
    for key in ("minimum", "maximum", "default"):
        assert wanted["limit"][key] == limit[key]


def test_what_the_pipeline_adds_to_older_endpoints_is_in_the_contract(
    spec: dict[str, Any],
) -> None:
    schemas = spec["components"]["schemas"]
    confirm = operation(spec, "/cases/{case_id}/hardship-assessment/latest/confirmations", "put")
    assert schema_of(confirm["responses"]["200"]) == "ConfirmationsOut"
    added = schemas["ConfirmationsOut"]["allOf"][1]["properties"]
    assert set(added) == {"resumed_job"} and "resumed_job" in ConfirmationsOut.model_fields
    assert "503" in confirm["responses"]

    assert "report_out_of_date" in schemas["LmRecommendationOut"]["properties"]
    assert "report_out_of_date" in LmRecommendationOut.model_fields
    assert schemas["SignOffOut"]["properties"]["current"]["default"] is True
    assert SignOffOut.model_fields["current"].default is True

    run = operation(spec, "/cases/{case_id}/lm-recommendation", "post")["responses"]["409"]
    assert "no_rule_set" in run["description"] and "no_loan_record" in run["description"]
    sign = operation(spec, "/cases/{case_id}/lm-recommendation/latest/sign-off", "post")
    assert "out_of_date" in sign["responses"]["409"]["description"]
