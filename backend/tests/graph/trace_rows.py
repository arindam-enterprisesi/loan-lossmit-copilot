"""Rows shaped like trace_reader's output, with the dangerous columns filled in on purpose
(a borrower name, an amount, free text) so the tests can show none of them reach the graph."""

from __future__ import annotations

import datetime as dt
from typing import Any

CASE = "11111111-1111-4111-8111-111111111111"
DOC = "22222222-2222-4222-8222-222222222222"
RUN = "33333333-3333-4333-8333-333333333333"
CALC = "44444444-4444-4444-8444-444444444444"
CALC2 = "44444444-4444-4444-8444-444444444445"
FLAG = "55555555-5555-4555-8555-555555555555"
REPORT = "66666666-6666-4666-8666-666666666666"
FINDING = "77777777-7777-4777-8777-777777777777"
AGENT = "88888888-8888-4888-8888-888888888888"
SIGN = "99999999-9999-4999-8999-999999999999"
USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TIMING = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
EVAL = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
OUTCOME = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
AT = dt.datetime(2026, 12, 10, 9, 30, tzinfo=dt.UTC)

BORROWER = "Angela Rivera"
AMOUNT = "7,914.55"


def lm_rows() -> dict[str, Any]:
    return {
        "case": {"id": CASE, "ref": "LM-0001", "pillar": "loss_mitigation", "product": "mortgage"},
        "documents": [{"id": DOC, "doc_type": "pay_stub"}],
        "runs": [
            {
                "id": RUN,
                "feature": "lm_recommendation",
                "status": "succeeded",
                "finished_at": AT,
                # the snapshot a run keeps of its settings; the banner is text, never copied
                "config_versions": {
                    "rule_set": {
                        "name": "sample_investor_a",
                        "version": "v1",
                        "label": "illustrative",
                        "hash": "ab" * 32,
                        "banner": "ILLUSTRATIVE RULES FOR DEMO",
                    },
                    "hardship": {
                        "name": "hardship",
                        "version": "2026-11-01.1",
                        "label": "illustrative",
                        "hash": "12" * 32,
                    },
                },
            }
        ],
        "config_links": [
            {
                "run_id": RUN,
                "kind": "rule_set",
                "name": "sample_investor_a",
                "version": "v1",
                "hash": "ab" * 32,
                "label": "illustrative",
            }
        ],
        "calculations": [
            {
                "id": CALC,
                "run_id": RUN,
                "name": "monthly_surplus",
                "unit": "USD",
                "value": AMOUNT,  # not selected by the reader; here to prove the builder ignores it
                "working": f"{BORROWER} earns {AMOUNT}",
                "evidence": [
                    {"document_id": DOC, "field": "gross_pay", "line_ids": ["p1-L31", "p1-L32"]},
                    {"calculation_id": CALC2, "name": "income"},
                    {"loan_record_id": "ee" * 16, "field": "balance"},
                ],
            },
            {"id": CALC2, "run_id": RUN, "name": "income", "unit": "USD", "evidence": None},
        ],
        "flags": [
            {
                "id": FLAG,
                "run_id": RUN,
                "code": "DI-CHK-02",
                "severity": "warning",
                "status": "open",
                "document_id": DOC,
                "message": f"{BORROWER} deposit of {AMOUNT} is unsourced",
                "evidence": {"document_id": DOC, "line_ids": ["p1-L40"], "working": AMOUNT},
            }
        ],
        "reports": [
            {
                "id": REPORT,
                "run_id": RUN,
                "kind": "lm_recommendation",
                "version": 1,
                "status": "signed_off",
                "sections": {
                    "narrative": f"{BORROWER} may be offered a plan",
                    "options": [{"name": "forbearance", "passage_ids": ["fnma-svc.D2-3.2-01"]}],
                    "guideline_references": [
                        {"passage_id": "reg-x-1024-41.c.1", "summary": "text"}
                    ],
                },
            }
        ],
        "findings": [
            {
                "id": FINDING,
                "report_id": REPORT,
                "priority": "high",
                "flag_id": FLAG,
                "title": f"{BORROWER} qualifies",
                "evidence": [
                    {"type": "rule", "id": "DI-CHK-02"},
                    {"type": "flag", "id": FLAG},
                    {"type": "calculation", "name": "monthly_surplus", "id": CALC},
                    {"type": "document", "document_id": DOC, "line_ids": ["p1-L31"]},
                    {"type": "checklist", "id": "pay_stub"},
                ],
            }
        ],
        "waterfall": [
            {
                "run_id": RUN,
                "option": "forbearance",
                "status": "met",
                "original_status": "met",
                "rule_set_version": "sample_investor_a_v1",
                "overridden": False,
                "conditions": [
                    {
                        "id": "FB-1",
                        "label": "Borrower may be approved",
                        "values": {"x": AMOUNT},
                        "passage_id": "sample-investor-a-v1.forbearance.1",
                        "status": "met",
                    }
                ],
            }
        ],
        "timing_items": [
            {
                "id": TIMING,
                "rule_id": "evaluation_30_day",
                "rules_version": "2026-12-09.1",
                "passage_id": "reg-x-1024-41.c.1",
                "working": f"due {AMOUNT}",
            }
        ],
        "timing_configs": [
            {
                "kind": "pipeline_settings",
                "name": "timing_rules",
                "version": "2026-12-09.1",
                "hash": "cd" * 32,
                "label": "illustrative",
            }
        ],
        "agent_runs": [
            {
                "id": AGENT,
                "run_id": RUN,
                "agent": "writer",
                "prompt_id": "lm-writer@5",
                "model": "claude-x",
                "provider": "anthropic",
                "attempt": 1,
                "output": {"text": BORROWER},
            }
        ],
        "tool_calls": [
            {
                "run_id": RUN,
                "agent": "writer",
                "evidence_refs": ["fnma-svc.D2-3.2-04", CALC, "p1-L31", "what_if.1.x", DOC],
                "result_summary": BORROWER,
            }
        ],
        "sign_offs": [
            {
                "id": SIGN,
                "report_id": REPORT,
                "report_version": 1,
                "signed_by": USER,
                "role": "loss_mitigation",
                "stage": "first",
                "outcome": "reviewed",
                "signed_at": AT,
                "note": f"{BORROWER} looks fine",
            }
        ],
        "evaluations": [],
        "outcomes": [],
        "events": [
            {
                "id": 7,
                "at": AT,
                "actor_id": USER,
                "action": "report.signed_off",
                "entity_id": REPORT,
            },
            {"id": 8, "at": AT, "actor_id": USER, "action": "guideline.asked", "entity_id": None},
        ],
    }


def pl_rows() -> dict[str, Any]:
    rows = lm_rows()
    rows["case"] = {
        "id": CASE,
        "ref": "LP-0001",
        "pillar": "underwriting",
        "product": "personal_loan",
    }
    rows["evaluations"] = [
        {"id": EVAL, "mode": "live", "pack_version": "pl-1", "pack_hash": "ef" * 32}
    ]
    rows["outcomes"] = [
        {
            "id": OUTCOME,
            "report_id": REPORT,
            "evaluation_id": EVAL,
            "outcome": "proceed",
            "recorded_by": USER,
            "created_at": AT,
            "reasons": f"{BORROWER}",
        }
    ]
    return rows
