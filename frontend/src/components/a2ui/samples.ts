// Sample answer cards for the Assistant, so the card styles can be seen without a model.
//
// Generated with the backend's own code (`build` in backend/app/agents/a2ui.py, and `compile_plan` in
// a2ui_compose.py for the ones a model lays out) from made-up look-up results, so these are exactly the
// messages the server sends. They are not a real case's data. To refresh
// them after the builder changes, rerun the generator and replace the list below.
import type { A2uiMessage } from "@/lib/a2ui";

export interface SampleCard {
  title: string;
  question: string;
  answer: string;
  /** Who laid the card out: a fixed template, or a model's plan compiled by the server (`a2ui_compose.py`). */
  layout: "fixed" | "model";
  messages: A2uiMessage[];
}

export const SAMPLES = [
  {
    "title": "Counting cases",
    "question": "How many cases are waiting on us, by copilot?",
    "answer": "Three personal loan files and one mortgage file are waiting on us.",
    "layout": "fixed",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_sample1_1",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "c6"
            },
            {
              "id": "c1",
              "component": "Stat",
              "label": "Personal loan",
              "value": "3"
            },
            {
              "id": "c2",
              "component": "Stat",
              "label": "Mortgage underwriting",
              "value": "1"
            },
            {
              "id": "c3",
              "component": "Heading",
              "text": "Cases by copilot",
              "eyebrow": "Cases waiting on us",
              "subtitle": "Counted by code from 4 case records"
            },
            {
              "id": "c4",
              "component": "Row",
              "children": [
                "c1",
                "c2"
              ],
              "wrap": true,
              "gap": 12
            },
            {
              "id": "c5",
              "component": "BarChart",
              "data": {
                "@path": "/counts"
              },
              "orientation": "horizontal"
            },
            {
              "id": "c6",
              "component": "Column",
              "children": [
                "c3",
                "c4",
                "c5"
              ],
              "gap": 14
            }
          ],
          "dataModel": {
            "counts": [
              {
                "label": "Personal loan",
                "value": 3,
                "tone": "plain"
              },
              {
                "label": "Mortgage underwriting",
                "value": 1,
                "tone": "plain"
              }
            ]
          },
          "metadata": {
            "kind": "count"
          }
        }
      }
    ]
  },
  {
    "title": "Listing cases",
    "question": "Which personal loan files have exceptions to review?",
    "answer": "Three personal loan files are listed below. Press Summarise to ask about one.",
    "layout": "fixed",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_sample2_1",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "c6"
            },
            {
              "id": "c1",
              "component": "Heading",
              "text": "Cases",
              "eyebrow": "Read from the case records",
              "subtitle": "3 found"
            },
            {
              "id": "c2",
              "component": "FilterForm",
              "form": {
                "@path": "/filter"
              }
            },
            {
              "id": "c3",
              "component": "Table",
              "columns": [
                {
                  "key": "case",
                  "label": "Case",
                  "kind": "case"
                },
                {
                  "key": "borrower",
                  "label": "Borrower"
                },
                {
                  "key": "copilot",
                  "label": "Copilot"
                },
                {
                  "key": "status",
                  "label": "Status",
                  "kind": "badge"
                },
                {
                  "key": "lane",
                  "label": "Queue lane",
                  "kind": "badge"
                },
                {
                  "key": "flags",
                  "label": "Open flags"
                },
                {
                  "key": "last",
                  "label": "Last activity"
                },
                {
                  "key": "action",
                  "label": "",
                  "kind": "action"
                }
              ],
              "rows": {
                "@path": "/cases"
              }
            },
            {
              "id": "c4",
              "component": "Divider"
            },
            {
              "id": "c5",
              "component": "Text",
              "text": "Look again with a filter",
              "tone": "muted"
            },
            {
              "id": "c6",
              "component": "Column",
              "children": [
                "c1",
                "c3",
                "c4",
                "c5",
                "c2"
              ],
              "gap": 14
            }
          ],
          "dataModel": {
            "filter": {
              "base": "Show the cases",
              "submit": "Show these cases",
              "fields": [
                {
                  "name": "copilot",
                  "label": "Copilot",
                  "phrase": "for {}",
                  "options": [
                    {
                      "value": "Mortgage underwriting",
                      "label": "Mortgage underwriting"
                    },
                    {
                      "value": "Mortgage loss mitigation",
                      "label": "Mortgage loss mitigation"
                    },
                    {
                      "value": "Personal loan",
                      "label": "Personal loan"
                    }
                  ]
                },
                {
                  "name": "status",
                  "label": "Status",
                  "phrase": "with the status {}",
                  "options": [
                    {
                      "value": "Open",
                      "label": "Open"
                    },
                    {
                      "value": "Referred",
                      "label": "Referred"
                    },
                    {
                      "value": "Started, not submitted",
                      "label": "Started, not submitted"
                    },
                    {
                      "value": "With our team",
                      "label": "With our team"
                    },
                    {
                      "value": "Draft",
                      "label": "Draft"
                    },
                    {
                      "value": "Submitted",
                      "label": "Submitted"
                    },
                    {
                      "value": "Checking documents",
                      "label": "Checking documents"
                    },
                    {
                      "value": "More information needed",
                      "label": "More information needed"
                    },
                    {
                      "value": "Waiting for your response",
                      "label": "Waiting for your response"
                    },
                    {
                      "value": "Outcome recorded",
                      "label": "Outcome recorded"
                    },
                    {
                      "value": "Withdrawn",
                      "label": "Withdrawn"
                    }
                  ]
                },
                {
                  "name": "lane",
                  "label": "Queue lane",
                  "phrase": "in the queue lane {}",
                  "options": [
                    {
                      "value": "Information missing",
                      "label": "Information missing"
                    },
                    {
                      "value": "Outside policy",
                      "label": "Outside policy"
                    },
                    {
                      "value": "Exceptions to review",
                      "label": "Exceptions to review"
                    },
                    {
                      "value": "No exceptions found",
                      "label": "No exceptions found"
                    }
                  ]
                }
              ]
            },
            "cases": [
              {
                "case": {
                  "caseRef": "PL-0001"
                },
                "borrower": "Marcus Alleyne",
                "copilot": "Personal loan",
                "status": {
                  "text": "With our team",
                  "tone": "plain"
                },
                "lane": {
                  "text": "Exceptions to review",
                  "tone": "watch"
                },
                "flags": "2",
                "last": "2026-12-08",
                "action": {
                  "label": "Summarise",
                  "event": {
                    "name": "ask_followup",
                    "userMessage": "Summarise PL-0001.",
                    "context": {
                      "caseRef": "PL-0001"
                    }
                  }
                }
              },
              {
                "case": {
                  "caseRef": "PL-0002"
                },
                "borrower": "Shanelle Greenidge",
                "copilot": "Personal loan",
                "status": {
                  "text": "With our team",
                  "tone": "plain"
                },
                "lane": {
                  "text": "Information missing",
                  "tone": "watch"
                },
                "flags": "1",
                "last": "2026-12-07",
                "action": {
                  "label": "Summarise",
                  "event": {
                    "name": "ask_followup",
                    "userMessage": "Summarise PL-0002.",
                    "context": {
                      "caseRef": "PL-0002"
                    }
                  }
                }
              },
              {
                "case": {
                  "caseRef": "PL-0003"
                },
                "borrower": "Trevor Boyce",
                "copilot": "Personal loan",
                "status": {
                  "text": "With our team",
                  "tone": "plain"
                },
                "lane": {
                  "text": "No exceptions found",
                  "tone": "good"
                },
                "flags": "0",
                "last": "2026-12-07",
                "action": {
                  "label": "Summarise",
                  "event": {
                    "name": "ask_followup",
                    "userMessage": "Summarise PL-0003.",
                    "context": {
                      "caseRef": "PL-0003"
                    }
                  }
                }
              }
            ]
          },
          "metadata": {
            "kind": "list"
          }
        }
      }
    ]
  },
  {
    "title": "One case",
    "question": "Summarise PL-0001.",
    "answer": "PL-0001 is with our team, with one rule outside the target and a payslip still needed.",
    "layout": "fixed",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_sample3_1",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "c26"
            },
            {
              "id": "c1",
              "component": "Heading",
              "text": "PL-0001",
              "eyebrow": "Personal loan",
              "subtitle": "Marcus Alleyne"
            },
            {
              "id": "c2",
              "component": "Badge",
              "text": "With our team",
              "tone": "plain"
            },
            {
              "id": "c3",
              "component": "Badge",
              "text": "Exceptions to review",
              "tone": "watch"
            },
            {
              "id": "c4",
              "component": "Badge",
              "text": "Waiting on us",
              "tone": "watch"
            },
            {
              "id": "c5",
              "component": "Stat",
              "label": "Amount requested",
              "value": "12,000.00",
              "hint": "BBD · 48 months"
            },
            {
              "id": "c6",
              "component": "Stat",
              "label": "Open flags",
              "value": "2"
            },
            {
              "id": "c7",
              "component": "Stat",
              "label": "Last activity",
              "value": "2026-12-08"
            },
            {
              "id": "c8",
              "component": "Row",
              "children": [
                "c2",
                "c3",
                "c4"
              ],
              "wrap": true,
              "gap": 8
            },
            {
              "id": "c9",
              "component": "Row",
              "children": [
                "c5",
                "c6",
                "c7"
              ],
              "wrap": true,
              "gap": 12
            },
            {
              "id": "c10",
              "component": "Facts",
              "items": [
                {
                  "label": "Purpose",
                  "value": "Vehicle"
                },
                {
                  "label": "Waiting on the borrower for",
                  "value": "A recent payslip"
                },
                {
                  "label": "Latest report",
                  "value": "Credit memo, version 1, Draft"
                }
              ]
            },
            {
              "id": "c11",
              "component": "Text",
              "text": "Checks recorded",
              "tone": "muted"
            },
            {
              "id": "c12",
              "component": "Badge",
              "text": "Employer: Clear",
              "tone": "good"
            },
            {
              "id": "c13",
              "component": "Badge",
              "text": "Sanctions aml: Clear",
              "tone": "good"
            },
            {
              "id": "c14",
              "component": "Row",
              "children": [
                "c12",
                "c13"
              ],
              "wrap": true,
              "gap": 8
            },
            {
              "id": "c15",
              "component": "Table",
              "columns": [
                {
                  "key": "rule",
                  "label": "Rule"
                },
                {
                  "key": "title",
                  "label": "Check"
                },
                {
                  "key": "status",
                  "label": "Result",
                  "kind": "badge"
                },
                {
                  "key": "detail",
                  "label": "Detail"
                }
              ],
              "rows": {
                "@path": "/rules"
              }
            },
            {
              "id": "c16",
              "component": "Details",
              "summary": "Rules not within policy (1)",
              "child": "c15",
              "open": true
            },
            {
              "id": "c17",
              "component": "Table",
              "columns": [
                {
                  "key": "figure",
                  "label": "Figure"
                },
                {
                  "key": "value",
                  "label": "Value"
                },
                {
                  "key": "working",
                  "label": "Working"
                }
              ],
              "rows": {
                "@path": "/figures"
              }
            },
            {
              "id": "c18",
              "component": "Details",
              "summary": "Affordability figures (2)",
              "child": "c17",
              "open": false
            },
            {
              "id": "c19",
              "component": "Table",
              "columns": [
                {
                  "key": "code",
                  "label": "Flag"
                },
                {
                  "key": "severity",
                  "label": "Severity",
                  "kind": "badge"
                },
                {
                  "key": "message",
                  "label": "Message"
                }
              ],
              "rows": {
                "@path": "/flags"
              }
            },
            {
              "id": "c20",
              "component": "Details",
              "summary": "Open flags (1)",
              "child": "c19",
              "open": true
            },
            {
              "id": "c21",
              "component": "CaseLink",
              "caseRef": "PL-0001",
              "label": "Open the case"
            },
            {
              "id": "c22",
              "component": "Text",
              "text": "Show documents"
            },
            {
              "id": "c23",
              "component": "Button",
              "child": "c22",
              "variant": "outline",
              "action": {
                "event": {
                  "name": "ask_followup",
                  "userMessage": "Show the documents for PL-0001.",
                  "context": {
                    "caseRef": "PL-0001"
                  }
                }
              }
            },
            {
              "id": "c24",
              "component": "Divider"
            },
            {
              "id": "c25",
              "component": "Row",
              "children": [
                "c21",
                "c23"
              ],
              "wrap": true,
              "gap": 8
            },
            {
              "id": "c26",
              "component": "Column",
              "children": [
                "c1",
                "c8",
                "c9",
                "c10",
                "c11",
                "c14",
                "c16",
                "c18",
                "c20",
                "c24",
                "c25"
              ],
              "gap": 12
            }
          ],
          "dataModel": {
            "rules": [
              {
                "rule": "BB-07",
                "title": "debt service ratio",
                "status": {
                  "text": "Exception",
                  "tone": "watch"
                },
                "detail": "34.10% is above the 30.00% target."
              }
            ],
            "figures": [
              {
                "figure": "Debt service ratio",
                "value": "34.10%",
                "working": "Monthly debt payments divided by gross monthly income"
              },
              {
                "figure": "Instalment",
                "value": "301.45",
                "working": "Standard rate over 48 months"
              }
            ],
            "flags": [
              {
                "code": "PL-W01",
                "severity": {
                  "text": "Warning",
                  "tone": "watch"
                },
                "message": "The payslip is older than 45 days."
              }
            ]
          },
          "metadata": {
            "kind": "case"
          }
        }
      }
    ]
  },
  {
    "title": "A case's documents",
    "question": "Show the documents for PL-0001.",
    "answer": "Two documents are on the file; the payslip is waiting for a review.",
    "layout": "fixed",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_sample4_1",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "c10"
            },
            {
              "id": "c1",
              "component": "Heading",
              "text": "Documents",
              "eyebrow": "PL-0001",
              "subtitle": "2 on the file"
            },
            {
              "id": "c2",
              "component": "Table",
              "columns": [
                {
                  "key": "file",
                  "label": "File"
                },
                {
                  "key": "type",
                  "label": "Type"
                },
                {
                  "key": "status",
                  "label": "Status",
                  "kind": "badge"
                },
                {
                  "key": "values",
                  "label": "Values read"
                }
              ],
              "rows": {
                "@path": "/documents"
              }
            },
            {
              "id": "c3",
              "component": "Table",
              "columns": [
                {
                  "key": "field",
                  "label": "Field"
                },
                {
                  "key": "value",
                  "label": "Value"
                },
                {
                  "key": "certainty",
                  "label": "Certainty"
                },
                {
                  "key": "review",
                  "label": "Review"
                }
              ],
              "rows": {
                "@path": "/values_1"
              }
            },
            {
              "id": "c4",
              "component": "Details",
              "summary": "Values read from payslip-nov.pdf",
              "child": "c3",
              "open": false
            },
            {
              "id": "c5",
              "component": "CaseLink",
              "caseRef": "PL-0001",
              "label": "Open the case"
            },
            {
              "id": "c6",
              "component": "Text",
              "text": "Summarise the case"
            },
            {
              "id": "c7",
              "component": "Button",
              "child": "c6",
              "variant": "outline",
              "action": {
                "event": {
                  "name": "ask_followup",
                  "userMessage": "Summarise PL-0001.",
                  "context": {
                    "caseRef": "PL-0001"
                  }
                }
              }
            },
            {
              "id": "c8",
              "component": "Divider"
            },
            {
              "id": "c9",
              "component": "Row",
              "children": [
                "c5",
                "c7"
              ],
              "wrap": true,
              "gap": 8
            },
            {
              "id": "c10",
              "component": "Column",
              "children": [
                "c1",
                "c2",
                "c4",
                "c8",
                "c9"
              ],
              "gap": 12
            }
          ],
          "dataModel": {
            "documents": [
              {
                "file": "payslip-nov.pdf",
                "type": "Payslip",
                "status": {
                  "text": "Needs review",
                  "tone": "watch"
                },
                "values": "2"
              },
              {
                "file": "job-letter.pdf",
                "type": "Job letter",
                "status": {
                  "text": "Reviewed",
                  "tone": "good"
                },
                "values": "0"
              }
            ],
            "values_1": [
              {
                "field": "employer",
                "value": "Island Trading Ltd",
                "certainty": "High",
                "review": "Unreviewed"
              },
              {
                "field": "net_pay",
                "value": "2083.61",
                "certainty": "Medium",
                "review": "Unreviewed"
              }
            ]
          },
          "metadata": {
            "kind": "documents"
          }
        }
      }
    ]
  },
  {
    "title": "A policy rule",
    "question": "What is the debt service ratio target for a personal loan?",
    "answer": "The debt service ratio target is 30% [BB-07].",
    "layout": "fixed",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_sample5_1",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "c9"
            },
            {
              "id": "c1",
              "component": "Heading",
              "text": "Personal loan policy",
              "eyebrow": "Rules this answer cites",
              "subtitle": "1 rule"
            },
            {
              "id": "c2",
              "component": "Badge",
              "text": "BB-07",
              "tone": "plain"
            },
            {
              "id": "c3",
              "component": "Text",
              "text": "debt service ratio"
            },
            {
              "id": "c4",
              "component": "Row",
              "children": [
                "c2",
                "c3"
              ],
              "wrap": true,
              "gap": 8
            },
            {
              "id": "c5",
              "component": "Text",
              "text": "The debt service ratio target is 30%; above 35% needs an exception."
            },
            {
              "id": "c6",
              "component": "Text",
              "text": "Barbados addendum, illustrative",
              "tone": "muted"
            },
            {
              "id": "c7",
              "component": "Column",
              "children": [
                "c4",
                "c5",
                "c6"
              ],
              "gap": 6
            },
            {
              "id": "c8",
              "component": "Card",
              "child": "c7"
            },
            {
              "id": "c9",
              "component": "Column",
              "children": [
                "c1",
                "c8"
              ],
              "gap": 12
            }
          ],
          "dataModel": {},
          "metadata": {
            "kind": "policy"
          }
        }
      }
    ]
  },
  {
    "title": "Where a mortgage file stands",
    "question": "Where is LM-0001 in the pipeline?",
    "answer": "Three stages are done, the budget is out of date and the confirmation is waiting on a person.",
    "layout": "fixed",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_sample6_1",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "c7"
            },
            {
              "id": "c1",
              "component": "Heading",
              "text": "Pipeline",
              "eyebrow": "LM-0001",
              "subtitle": "3 of 8 stages done"
            },
            {
              "id": "c2",
              "component": "Flowchart",
              "data": {
                "@path": "/pipeline"
              }
            },
            {
              "id": "c3",
              "component": "CaseLink",
              "caseRef": "LM-0001",
              "label": "Open the case"
            },
            {
              "id": "c4",
              "component": "Text",
              "text": "Show status history"
            },
            {
              "id": "c5",
              "component": "Button",
              "child": "c4",
              "variant": "outline",
              "action": {
                "event": {
                  "name": "ask_followup",
                  "userMessage": "Show the status history of LM-0001.",
                  "context": {
                    "caseRef": "LM-0001"
                  }
                }
              }
            },
            {
              "id": "c6",
              "component": "Row",
              "children": [
                "c3",
                "c5"
              ],
              "wrap": true,
              "gap": 8
            },
            {
              "id": "c7",
              "component": "Column",
              "children": [
                "c1",
                "c2",
                "c6"
              ],
              "gap": 12
            }
          ],
          "dataModel": {
            "pipeline": {
              "nodes": [
                {
                  "id": "intake",
                  "label": "Intake",
                  "tone": "good",
                  "note": "Done"
                },
                {
                  "id": "documents",
                  "label": "Documents",
                  "tone": "good",
                  "note": "Done"
                },
                {
                  "id": "hardship_reading",
                  "label": "Hardship letter reading",
                  "tone": "good",
                  "note": "Done"
                },
                {
                  "id": "budget",
                  "label": "Budget",
                  "tone": "watch",
                  "note": "Out of date"
                },
                {
                  "id": "confirmation",
                  "label": "Confirmation",
                  "tone": "watch",
                  "note": "Waiting on a person: A person has to confirm the figures read from the letter"
                },
                {
                  "id": "rules",
                  "label": "Rules and lender view",
                  "tone": "plain",
                  "note": "Not started"
                },
                {
                  "id": "research",
                  "label": "Research",
                  "tone": "plain",
                  "note": "Not started"
                },
                {
                  "id": "report",
                  "label": "Report",
                  "tone": "plain",
                  "note": "Not started"
                }
              ],
              "edges": [
                {
                  "from": "intake",
                  "to": "documents"
                },
                {
                  "from": "documents",
                  "to": "hardship_reading"
                },
                {
                  "from": "hardship_reading",
                  "to": "budget"
                },
                {
                  "from": "hardship_reading",
                  "to": "confirmation"
                },
                {
                  "from": "budget",
                  "to": "rules"
                },
                {
                  "from": "confirmation",
                  "to": "rules"
                },
                {
                  "from": "rules",
                  "to": "research"
                },
                {
                  "from": "research",
                  "to": "report"
                }
              ]
            }
          },
          "metadata": {
            "kind": "pipeline"
          }
        }
      }
    ]
  },
  {
    "title": "A case's history",
    "question": "Show the status history of LM-0001.",
    "answer": "The case was submitted, then picked up by the team.",
    "layout": "fixed",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_sample7_1",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "c7"
            },
            {
              "id": "c1",
              "component": "Heading",
              "text": "Status history",
              "eyebrow": "LM-0001",
              "subtitle": "2 status changes"
            },
            {
              "id": "c2",
              "component": "Timeline",
              "items": {
                "@path": "/history"
              }
            },
            {
              "id": "c3",
              "component": "CaseLink",
              "caseRef": "LM-0001",
              "label": "Open the case"
            },
            {
              "id": "c4",
              "component": "Text",
              "text": "Summarise the case"
            },
            {
              "id": "c5",
              "component": "Button",
              "child": "c4",
              "variant": "outline",
              "action": {
                "event": {
                  "name": "ask_followup",
                  "userMessage": "Summarise LM-0001.",
                  "context": {
                    "caseRef": "LM-0001"
                  }
                }
              }
            },
            {
              "id": "c6",
              "component": "Row",
              "children": [
                "c3",
                "c5"
              ],
              "wrap": true,
              "gap": 8
            },
            {
              "id": "c7",
              "component": "Column",
              "children": [
                "c1",
                "c2",
                "c6"
              ],
              "gap": 12
            }
          ],
          "dataModel": {
            "history": [
              {
                "when": "2026-12-08",
                "title": "With our team",
                "detail": "From Submitted · Picked up by the loss mitigation specialist · a team member",
                "tone": "plain"
              },
              {
                "when": "2026-12-07",
                "title": "Submitted",
                "detail": "From Draft · the system",
                "tone": "plain"
              }
            ]
          },
          "metadata": {
            "kind": "history"
          }
        }
      }
    ]
  },
  {
    "title": "Counts as a donut chart",
    "question": "How many cases are waiting on us, by copilot?",
    "answer": "Three personal loan files and one mortgage file are waiting on us.",
    "layout": "model",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_composed",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "body"
            },
            {
              "id": "body",
              "component": "Column",
              "children": [
                "head",
                "donut"
              ],
              "gap": 12
            },
            {
              "id": "head",
              "component": "Heading",
              "text": "Where the waiting work is",
              "eyebrow": "Cases waiting on us",
              "subtitle": {
                "@path": "/k1_counted"
              }
            },
            {
              "id": "donut",
              "component": "DonutChart",
              "data": {
                "@path": "/k1_counts"
              },
              "title": "Cases by copilot"
            }
          ],
          "dataModel": {
            "k1_counted": "Counted by code from 4 case records",
            "k1_counts": [
              {
                "label": "Personal loan",
                "value": 3,
                "tone": "plain"
              },
              {
                "label": "Mortgage underwriting",
                "value": 1,
                "tone": "plain"
              }
            ]
          },
          "metadata": {
            "kind": "composed"
          }
        }
      }
    ]
  },
  {
    "title": "A case, shaped by the question",
    "question": "Why is PL-0001 outside the target?",
    "answer": "PL-0001 has one rule outside its target, the debt service ratio.",
    "layout": "model",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_composed",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "body"
            },
            {
              "id": "body",
              "component": "Column",
              "children": [
                "head",
                "badges",
                "stats",
                "rules",
                "go"
              ],
              "gap": 12
            },
            {
              "id": "head",
              "component": "Heading",
              "text": {
                "@path": "/k1_ref"
              },
              "eyebrow": "Rules to look at first",
              "subtitle": {
                "@path": "/k1_borrower"
              }
            },
            {
              "id": "badges",
              "component": "Badges",
              "items": {
                "@path": "/k1_badges"
              }
            },
            {
              "id": "stats",
              "component": "Stats",
              "items": {
                "@path": "/k1_stats"
              }
            },
            {
              "id": "rules",
              "component": "Details",
              "summary": "Rules not within policy",
              "child": "rules_table",
              "open": true
            },
            {
              "id": "rules_table",
              "component": "Table",
              "columns": [
                {
                  "key": "rule",
                  "label": "Rule"
                },
                {
                  "key": "title",
                  "label": "Check"
                },
                {
                  "key": "status",
                  "label": "Result",
                  "kind": "badge"
                },
                {
                  "key": "detail",
                  "label": "Detail"
                }
              ],
              "rows": {
                "@path": "/k1_rules"
              }
            },
            {
              "id": "go",
              "component": "Row",
              "children": [
                "docs",
                "link"
              ],
              "wrap": true,
              "gap": 12
            },
            {
              "id": "docs",
              "component": "Button",
              "child": "docs_label",
              "variant": "outline",
              "action": {
                "event": {
                  "name": "ask_followup",
                  "userMessage": "Show the documents for PL-0001.",
                  "context": {
                    "caseRef": "PL-0001"
                  }
                }
              }
            },
            {
              "id": "docs_label",
              "component": "Text",
              "text": "Documents of PL-0001"
            },
            {
              "id": "link",
              "component": "CaseLink",
              "caseRef": "PL-0001",
              "label": "Open the case"
            }
          ],
          "dataModel": {
            "k1_ref": "PL-0001",
            "k1_borrower": "Marcus Alleyne",
            "k1_badges": [
              {
                "text": "With our team",
                "tone": "plain"
              },
              {
                "text": "Exceptions to review",
                "tone": "watch"
              },
              {
                "text": "Waiting on us",
                "tone": "watch"
              }
            ],
            "k1_stats": [
              {
                "label": "Amount requested",
                "value": "12,000.00",
                "hint": "BBD · 48 months"
              },
              {
                "label": "Open flags",
                "value": "2"
              },
              {
                "label": "Last activity",
                "value": "2026-12-08"
              }
            ],
            "k1_rules": [
              {
                "rule": "BB-07",
                "title": "debt service ratio",
                "status": {
                  "text": "Exception",
                  "tone": "watch"
                },
                "detail": "34.10% is above the 30.00% target."
              }
            ]
          },
          "metadata": {
            "kind": "composed"
          }
        }
      }
    ]
  },
  {
    "title": "Pipeline and history together",
    "question": "Where is LM-0001, and how did it get there?",
    "answer": "The confirmation is waiting on a person. The case was submitted and then picked up.",
    "layout": "model",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_composed",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "body"
            },
            {
              "id": "body",
              "component": "Column",
              "children": [
                "head",
                "flow",
                "line"
              ],
              "gap": 12
            },
            {
              "id": "head",
              "component": "Heading",
              "text": "How this file is moving",
              "eyebrow": "Loss mitigation",
              "subtitle": {
                "@path": "/k1_progress"
              }
            },
            {
              "id": "flow",
              "component": "Flowchart",
              "data": {
                "@path": "/k1_pipeline"
              }
            },
            {
              "id": "line",
              "component": "Timeline",
              "items": {
                "@path": "/k2_history"
              },
              "caption": "Status changes, newest first"
            }
          ],
          "dataModel": {
            "k1_progress": "3 of 8 stages done",
            "k1_pipeline": {
              "nodes": [
                {
                  "id": "intake",
                  "label": "Intake",
                  "tone": "good",
                  "note": "Done"
                },
                {
                  "id": "documents",
                  "label": "Documents",
                  "tone": "good",
                  "note": "Done"
                },
                {
                  "id": "hardship_reading",
                  "label": "Hardship letter reading",
                  "tone": "good",
                  "note": "Done"
                },
                {
                  "id": "budget",
                  "label": "Budget",
                  "tone": "watch",
                  "note": "Out of date"
                },
                {
                  "id": "confirmation",
                  "label": "Confirmation",
                  "tone": "watch",
                  "note": "Waiting on a person: A person has to confirm the figures read from the letter"
                },
                {
                  "id": "rules",
                  "label": "Rules and lender view",
                  "tone": "plain",
                  "note": "Not started"
                },
                {
                  "id": "research",
                  "label": "Research",
                  "tone": "plain",
                  "note": "Not started"
                },
                {
                  "id": "report",
                  "label": "Report",
                  "tone": "plain",
                  "note": "Not started"
                }
              ],
              "edges": [
                {
                  "from": "intake",
                  "to": "documents"
                },
                {
                  "from": "documents",
                  "to": "hardship_reading"
                },
                {
                  "from": "hardship_reading",
                  "to": "budget"
                },
                {
                  "from": "hardship_reading",
                  "to": "confirmation"
                },
                {
                  "from": "budget",
                  "to": "rules"
                },
                {
                  "from": "confirmation",
                  "to": "rules"
                },
                {
                  "from": "rules",
                  "to": "research"
                },
                {
                  "from": "research",
                  "to": "report"
                }
              ]
            },
            "k2_history": [
              {
                "when": "2026-12-08",
                "title": "With our team",
                "detail": "From Submitted · Picked up by the loss mitigation specialist · a team member",
                "tone": "plain"
              },
              {
                "when": "2026-12-07",
                "title": "Submitted",
                "detail": "From Draft · the system",
                "tone": "plain"
              }
            ]
          },
          "metadata": {
            "kind": "composed"
          }
        }
      }
    ]
  },
  {
    "title": "Cases, a chart and a filter",
    "question": "Show me the personal loan files.",
    "answer": "Three personal loan files are listed. The chart shows where they stand.",
    "layout": "model",
    "messages": [
      {
        "version": "1.0",
        "createSurface": {
          "surfaceId": "s_composed",
          "catalogId": "urn:lending-copilot:a2ui:assistant:v1",
          "components": [
            {
              "id": "root",
              "component": "Card",
              "child": "body"
            },
            {
              "id": "body",
              "component": "Column",
              "children": [
                "head",
                "bars",
                "table",
                "form"
              ],
              "gap": 12
            },
            {
              "id": "head",
              "component": "Heading",
              "text": "Personal loan files",
              "subtitle": {
                "@path": "/k1_found"
              }
            },
            {
              "id": "bars",
              "component": "BarChart",
              "data": {
                "@path": "/k1_by_status"
              },
              "title": "Cases by status",
              "orientation": "horizontal"
            },
            {
              "id": "table",
              "component": "Table",
              "columns": [
                {
                  "key": "case",
                  "label": "Case",
                  "kind": "case"
                },
                {
                  "key": "borrower",
                  "label": "Borrower"
                },
                {
                  "key": "copilot",
                  "label": "Copilot"
                },
                {
                  "key": "status",
                  "label": "Status",
                  "kind": "badge"
                },
                {
                  "key": "lane",
                  "label": "Queue lane",
                  "kind": "badge"
                },
                {
                  "key": "flags",
                  "label": "Open flags"
                },
                {
                  "key": "last",
                  "label": "Last activity"
                },
                {
                  "key": "action",
                  "label": "",
                  "kind": "action"
                }
              ],
              "rows": {
                "@path": "/k1_cases"
              }
            },
            {
              "id": "form",
              "component": "FilterForm",
              "form": {
                "@path": "/k1_filter"
              }
            }
          ],
          "dataModel": {
            "k1_found": "3 found",
            "k1_by_status": [
              {
                "label": "More information needed",
                "value": 1,
                "tone": "plain"
              },
              {
                "label": "Outcome recorded",
                "value": 1,
                "tone": "plain"
              },
              {
                "label": "With our team",
                "value": 1,
                "tone": "plain"
              }
            ],
            "k1_cases": [
              {
                "case": {
                  "caseRef": "PL-0001"
                },
                "borrower": "Marcus Alleyne",
                "copilot": "Personal loan",
                "status": {
                  "text": "With our team",
                  "tone": "plain"
                },
                "lane": {
                  "text": "Exceptions to review",
                  "tone": "watch"
                },
                "flags": "2",
                "last": "2026-12-08",
                "action": {
                  "label": "Summarise",
                  "event": {
                    "name": "ask_followup",
                    "userMessage": "Summarise PL-0001.",
                    "context": {
                      "caseRef": "PL-0001"
                    }
                  }
                }
              },
              {
                "case": {
                  "caseRef": "PL-0002"
                },
                "borrower": "Shanelle Greenidge",
                "copilot": "Personal loan",
                "status": {
                  "text": "More information needed",
                  "tone": "plain"
                },
                "lane": {
                  "text": "Information missing",
                  "tone": "watch"
                },
                "flags": "1",
                "last": "2026-12-07",
                "action": {
                  "label": "Summarise",
                  "event": {
                    "name": "ask_followup",
                    "userMessage": "Summarise PL-0002.",
                    "context": {
                      "caseRef": "PL-0002"
                    }
                  }
                }
              },
              {
                "case": {
                  "caseRef": "PL-0003"
                },
                "borrower": "Trevor Boyce",
                "copilot": "Personal loan",
                "status": {
                  "text": "Outcome recorded",
                  "tone": "plain"
                },
                "lane": {
                  "text": "No exceptions found",
                  "tone": "good"
                },
                "flags": "0",
                "last": "2026-12-07",
                "action": {
                  "label": "Summarise",
                  "event": {
                    "name": "ask_followup",
                    "userMessage": "Summarise PL-0003.",
                    "context": {
                      "caseRef": "PL-0003"
                    }
                  }
                }
              }
            ],
            "k1_filter": {
              "base": "Show the cases",
              "submit": "Show these cases",
              "fields": [
                {
                  "name": "copilot",
                  "label": "Copilot",
                  "phrase": "for {}",
                  "options": [
                    {
                      "value": "Mortgage underwriting",
                      "label": "Mortgage underwriting"
                    },
                    {
                      "value": "Mortgage loss mitigation",
                      "label": "Mortgage loss mitigation"
                    },
                    {
                      "value": "Personal loan",
                      "label": "Personal loan"
                    }
                  ]
                },
                {
                  "name": "status",
                  "label": "Status",
                  "phrase": "with the status {}",
                  "options": [
                    {
                      "value": "Open",
                      "label": "Open"
                    },
                    {
                      "value": "Referred",
                      "label": "Referred"
                    },
                    {
                      "value": "Started, not submitted",
                      "label": "Started, not submitted"
                    },
                    {
                      "value": "With our team",
                      "label": "With our team"
                    },
                    {
                      "value": "Draft",
                      "label": "Draft"
                    },
                    {
                      "value": "Submitted",
                      "label": "Submitted"
                    },
                    {
                      "value": "Checking documents",
                      "label": "Checking documents"
                    },
                    {
                      "value": "More information needed",
                      "label": "More information needed"
                    },
                    {
                      "value": "Waiting for your response",
                      "label": "Waiting for your response"
                    },
                    {
                      "value": "Outcome recorded",
                      "label": "Outcome recorded"
                    },
                    {
                      "value": "Withdrawn",
                      "label": "Withdrawn"
                    }
                  ]
                },
                {
                  "name": "lane",
                  "label": "Queue lane",
                  "phrase": "in the queue lane {}",
                  "options": [
                    {
                      "value": "Information missing",
                      "label": "Information missing"
                    },
                    {
                      "value": "Outside policy",
                      "label": "Outside policy"
                    },
                    {
                      "value": "Exceptions to review",
                      "label": "Exceptions to review"
                    },
                    {
                      "value": "No exceptions found",
                      "label": "No exceptions found"
                    }
                  ]
                }
              ]
            }
          },
          "metadata": {
            "kind": "composed"
          }
        }
      }
    ]
  }
] as unknown as SampleCard[];
