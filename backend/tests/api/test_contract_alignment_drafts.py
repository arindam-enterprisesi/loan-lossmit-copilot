"""The case communications endpoints agree with contracts/openapi.yaml (task T062)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_args

import pytest
import yaml

from app.api.schemas.drafts import (
    DraftAccepted,
    DraftActionOut,
    DraftCheckOut,
    DraftCreateIn,
    DraftFactOut,
    DraftHistoryOut,
    DraftJobAccepted,
    DraftListOut,
    DraftOut,
    DraftReleaseOut,
    DraftSectionEditIn,
    DraftSectionOut,
    DraftState,
    DraftSummaryOut,
    DraftTemplateOut,
    DraftTypeOut,
    DraftVersionIn,
    ReleaseBlocker,
)
from app.db.enums import DraftType
from app.main import API_PREFIX, app

CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "openapi.yaml"
MODELS = (
    DraftAccepted,
    DraftActionOut,
    DraftCheckOut,
    DraftCreateIn,
    DraftFactOut,
    DraftHistoryOut,
    DraftJobAccepted,
    DraftListOut,
    DraftOut,
    DraftReleaseOut,
    DraftSectionEditIn,
    DraftSectionOut,
    DraftSummaryOut,
    DraftTemplateOut,
    DraftTypeOut,
    DraftVersionIn,
)
ITEM = "/cases/{case_id}/drafts/{draft_id}"


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def schema_of(response: dict[str, Any]) -> str:
    return str(response["content"]["application/json"]["schema"]["$ref"]).rsplit("/", 1)[-1]


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__name__)
def test_each_draft_shape_has_the_contracts_names_and_required_parts(
    spec: dict[str, Any], model: Any
) -> None:
    schema = spec["components"]["schemas"][model.__name__]
    assert set(model.model_fields) == set(schema["properties"])
    always = {n for n, f in model.model_fields.items() if f.is_required()}
    assert set(schema.get("required", [])) == always


def test_the_types_states_and_refusals_are_the_contracts(spec: dict[str, Any]) -> None:
    schemas = spec["components"]["schemas"]
    assert schemas["DraftType"]["enum"] == [t.value for t in DraftType]
    assert set(schemas["DraftOut"]["properties"]["state"]["enum"]) == set(get_args(DraftState))
    blockers = schemas["DraftOut"]["properties"]["release_blockers"]["items"]["enum"]
    assert set(blockers) == set(get_args(ReleaseBlocker))
    refusals = spec["paths"][f"{ITEM}/release"]["post"]["responses"]["409"]["description"]
    for code in (*get_args(ReleaseBlocker), "on_hold", "second_review_outstanding"):
        assert code in refusals, code


@pytest.mark.parametrize(
    ("path", "method", "operation_id", "status", "schema"),
    [
        ("/cases/{case_id}/drafts", "post", "createDraft", "202", "DraftAccepted"),
        ("/cases/{case_id}/drafts", "get", "listDrafts", "200", "DraftListOut"),
        (ITEM, "get", "getDraft", "200", "DraftOut"),
        (f"{ITEM}/sections/{{section_id}}", "patch", "editDraftSection", "200", "DraftOut"),
        (
            f"{ITEM}/sections/{{section_id}}/regenerate",
            "post",
            "regenerateDraftSection",
            "202",
            "DraftJobAccepted",
        ),
        (f"{ITEM}/review", "post", "reviewDraft", "200", "DraftOut"),
        (f"{ITEM}/release", "post", "releaseDraft", "200", "DraftReleaseOut"),
    ],
)
def test_the_seven_endpoints_are_in_the_contract_and_served(
    spec: dict[str, Any], path: str, method: str, operation_id: str, status: str, schema: str
) -> None:
    wanted = spec["paths"][path][method]
    served = app.openapi()["paths"][API_PREFIX + path][method]
    assert wanted["operationId"] == served["operationId"] == operation_id
    assert schema_of(wanted["responses"][status]) == schema
    assert schema_of(served["responses"][status]) == schema
