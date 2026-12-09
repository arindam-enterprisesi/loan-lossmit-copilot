"""The second review's shapes and refusals agree with contracts/openapi.yaml (task T096)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from app.api.schemas.reports import LmRecommendationOut, ReturnIn, ReviewOut, ReviewRecordOut
from app.main import API_PREFIX, app

CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "openapi.yaml"
RETURN = "/cases/{case_id}/lm-recommendation/latest/return"
LOCKED = [
    "uploadDocuments",
    "reviewField",
    "setDocumentType",
    "putCaseProfile",
    "runCompleteness",
    "overrideCompletenessItem",
    "runHardshipReading",
    "confirmHardshipItems",
    "adjustBudgetLine",
    "recordCaseEvent",
    "startLmPipeline",
    "runLmRecommendation",
    "rerunLmAgent",
    "overrideLmCondition",
    "addLmAnnotation",
    "createDraft",
    "editDraftSection",
    "regenerateDraftSection",
]


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


@pytest.mark.parametrize("model", (ReturnIn, ReviewOut, ReviewRecordOut), ids=lambda m: m.__name__)
def test_each_review_shape_has_the_contracts_names_and_required_parts(
    spec: dict[str, Any], model: Any
) -> None:
    schema = spec["components"]["schemas"][model.__name__]
    assert set(model.model_fields) == set(schema["properties"])
    assert set(schema["required"]) == {n for n, f in model.model_fields.items() if f.is_required()}
    served = app.openapi()["components"]["schemas"][model.__name__]["properties"]
    for name in ("state", "stage", "outcome"):
        if name in served:
            listed = (
                served[name].get("enum")
                or app.openapi()["components"]["schemas"][served[name]["$ref"].rsplit("/", 1)[-1]][
                    "enum"
                ]
            )
            assert schema["properties"][name]["enum"] == listed


def test_the_return_and_the_review_are_in_the_contract_and_served(spec: dict[str, Any]) -> None:
    wanted = spec["paths"][RETURN]["post"]
    served = app.openapi()["paths"][API_PREFIX + RETURN]["post"]
    assert wanted["operationId"] == served["operationId"] == "returnLmRecommendation"
    assert "review" in spec["components"]["schemas"]["LmRecommendationOut"]["required"]
    assert LmRecommendationOut.model_fields["review"].is_required()
    sign_off = spec["paths"][RETURN.replace("return", "sign-off")]["post"]
    assert "same_reviewer" in sign_off["responses"]["409"]["description"]


def test_every_locked_action_names_the_refusal(spec: dict[str, Any]) -> None:
    operations = {
        op["operationId"]: op
        for item in spec["paths"].values()
        for method, op in item.items()
        if method in {"post", "put", "patch"}
    }
    for name in LOCKED:
        refusal = operations[name]["responses"]["409"]["description"]
        assert "second_review_in_progress" in refusal, name
