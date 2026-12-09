"""The intake endpoints agree with contracts/openapi.yaml (task T075)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from app.api.schemas.intake import (
    CaseEventIn,
    CaseEventOut,
    IntakeLoanRecordOut,
    IntakeOut,
    RecordedByOut,
)
from app.db.enums import CaseEventKind, LoanRecordSource
from app.main import API_PREFIX, app

CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "openapi.yaml"
MODELS = (CaseEventIn, CaseEventOut, IntakeLoanRecordOut, IntakeOut, RecordedByOut)


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def schema_of(response: dict[str, Any]) -> str:
    return str(response["content"]["application/json"]["schema"]["$ref"]).rsplit("/", 1)[-1]


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__name__)
def test_each_intake_shape_has_the_contracts_names_and_required_parts(
    spec: dict[str, Any], model: Any
) -> None:
    schema = spec["components"]["schemas"][model.__name__]
    assert set(model.model_fields) == set(schema["properties"])
    always = {n for n, f in model.model_fields.items() if f.is_required()}
    assert set(schema.get("required", [])) == always


def test_the_kinds_sources_and_refusals_are_the_contracts(spec: dict[str, Any]) -> None:
    schemas = spec["components"]["schemas"]
    assert schemas["CaseEventKind"]["enum"] == [k.value for k in CaseEventKind]
    sources = schemas["IntakeLoanRecordOut"]["properties"]["source"]["enum"]
    assert sources == [s.value for s in LoanRecordSource]
    responses = spec["paths"]["/cases/{case_id}/events"]["post"]["responses"]
    assert "reason_required" in responses["422"]["description"]
    for code in ("already_recorded", "already_corrected"):
        assert code in responses["409"]["description"], code


@pytest.mark.parametrize(
    ("path", "method", "operation_id", "status"),
    [
        ("/cases/{case_id}/intake", "get", "getIntake", "200"),
        ("/cases/{case_id}/events", "post", "recordCaseEvent", "201"),
    ],
)
def test_both_endpoints_are_in_the_contract_and_served(
    spec: dict[str, Any], path: str, method: str, operation_id: str, status: str
) -> None:
    wanted = spec["paths"][path][method]
    served = app.openapi()["paths"][API_PREFIX + path][method]
    assert wanted["operationId"] == served["operationId"] == operation_id
    assert schema_of(wanted["responses"][status]) == "IntakeOut"
    assert schema_of(served["responses"][status]) == "IntakeOut"
