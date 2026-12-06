# HTTP API changes

Design input for the PRs to `contracts/openapi.yaml`. Each phase's contract PR is merged before the
code and the frontend that use it. All paths are under `/api/v1`.

Access for every path: readers see only cases of their pillar (an underwriter gets 404);
actions need the `loss_mitigation` role; an administrator gets 403 on actions.

## Phase 1: pipeline

| Method and path | Purpose | Returns |
|---|---|---|
| `POST /cases/{case_id}/lm-pipeline` | Start or continue. A second start while one is queued or running returns that job | 202 `{job}` |
| `GET /cases/{case_id}/lm-pipeline` | Stage list, what is waiting on a person, what is out of date | 200 `Pipeline` |
| `GET /cases/{case_id}/lm-pipeline/events?cursor=&limit=` | Event log, newest first | 200 `{events, next_cursor}` |

```yaml
Pipeline:
  run_id: uuid | null
  job: Job | null
  next_action: {kind: start|confirm|provide|rerun|review|none, message: string}
  rule_set: {name, version, label, banner} | null
  stages:
    - stage: intake|documents|hardship_reading|budget|confirmation|rules|research|report
      status: not_started|running|done|out_of_date|waiting|blocked|failed
      reason: string | null
      output: {type, id} | null
      finished_at: datetime | null
Event:
  at: datetime
  actor: {id | null, role}
  action: string
  item: {type, id}
  summary: string        # IDs and figures, never document text
```

Changed:
- `PUT .../hardship-assessment/latest/confirmations`: when all four items are confirmed and a pass
  is paused, it is resumed; the response gains `resumed_job: Job | null`.
- `POST .../lm-recommendation`: `409 no_rule_set` or `409 no_loan_record`.
- `GET .../lm-recommendation/latest`: gains `report_out_of_date: boolean`; the report may belong to
  an earlier run. Each sign-off gains `current: boolean`.

## Phase 2: report

| Method and path | Purpose |
|---|---|
| `POST /cases/{case_id}/lm-recommendation/latest/annotations` | `{section, text}`; returns the recommendation with `annotations: [{id, section, text, by, at}]`. The frontend already calls this shape |

Changed: report `sections` gain `options` and `scenarios`; each agent run gains `skills: [string]`;
agent names gain `regulation_researcher` and `communications_drafter`.
`POST .../agents/{agent}/rerun` is unchanged (researcher, writer, critic).

## Phase 3: drafts

| Method and path | Purpose |
|---|---|
| `POST /cases/{case_id}/drafts` | `{type}`; 202 `{job, draft_id}`; `409 not_available_yet` (FR-038) |
| `GET /cases/{case_id}/drafts` | Drafts and which types are available |
| `GET /cases/{case_id}/drafts/{draft_id}` | Current version: sections, facts, check results, state, history |
| `PATCH /cases/{case_id}/drafts/{draft_id}/sections/{section_id}` | `{text, version}`; free sections only (`422 fixed_section`, `409 edit_conflict`) |
| `POST /cases/{case_id}/drafts/{draft_id}/sections/{section_id}/regenerate` | 202 `{job}` |
| `POST /cases/{case_id}/drafts/{draft_id}/review` | `{version}`: records a review |
| `POST /cases/{case_id}/drafts/{draft_id}/release` | `{version}`: records a release and returns `copy_text` with `notice: "The system does not send this document."` |

Release refusals: `409 not_reviewed`, `409 failed_checks`, `409 out_of_date`, `409 on_hold`,
`409 second_review_outstanding`. Each review and release record in a draft carries
`current: boolean`.

## Phase 4: intake

| Method and path | Purpose |
|---|---|
| `GET /cases/{case_id}/intake` | Investor and loan status with their sources, rule set, events and their history |
| `POST /cases/{case_id}/events` | `{kind, event_date, corrects?, reason?}`; `422 reason_required` |

## Phase 5: compliance clock

| Method and path | Purpose |
|---|---|
| `GET /cases/{case_id}/compliance-clock` | `{date_in_use, date_source: reference_date\|today, notice, items}` |
| `POST /cases/{case_id}/compliance-clock/items/{item_id}/dealt-with` | `{reason}` |
| `POST /cases/{case_id}/compliance-clock/items/{item_id}/hold-override` | `{step, draft_type?, reason}` |

An item: `{id, rule_id, title, passage_id, label, due_date | null, working, status, holds,
actions, facts_to_check}`. `notice` is "Not legal advice; confirm with your compliance team."
With no rules configured, `items` is empty and `message` says none are configured.

## Phase 6: second review

| Method and path | Purpose |
|---|---|
| `POST .../lm-recommendation/latest/sign-off` | Existing. Records the first or second review as the state requires; `409 same_reviewer`, `409 out_of_date`, `409 on_hold` |
| `POST .../lm-recommendation/latest/return` | `{reason}`, second reviewer only |

`GET .../lm-recommendation/latest` gains
`review: {state, second_required, reasons, records: [{stage, outcome, by, at, note, current}]}`.
While a second review is outstanding, these return `409 second_review_in_progress` for anyone but
the first reviewer: document upload, field review, document type, case profile, completeness run
and override, hardship reading, confirmations, budget adjustment, case events, pipeline start,
recommendation run and agent re-run, condition override, annotation, and draft create, edit and
regenerate. Sign-off, return, draft review and release, and compliance clock actions are not
locked.
