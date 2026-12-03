# Data Model: End-to-End Agentic Loss Mitigation Pipeline

Spec entities are in [spec.md](spec.md); decisions behind this are in [research.md](research.md).

## Conventions for every new table

- `id`, `case_id`, `tenant_id`, `created_at`; row-level security with the `tenant_isolation` policy
  and the trigger that fills `tenant_id` (pattern of migrations 0030 to 0033).
- Rows are only added. A change is a new row; nothing a person or the system wrote is edited
  (constitution VI). Every action also writes an `audit_events` row.
- Money and ratios are `Decimal` / `NUMERIC`. Every figure carries its working.
- Each migration is its own small PR, merged before the code that uses it. Numbers below assume
  0035 is the next free one; use the next free number at the time.

## Migration 0035 (phase 1 and 2): pipeline

### `analysis_runs.feature` (CHECK)
Adds `lm_pipeline` and `lm_communication`.

### `agent_runs` and `agent_tool_calls`
- `agent` CHECK adds `regulation_researcher` and `communications_drafter`.
- `agent_runs.skills` `JSONB NULL`: list of `name@version` used.
- `AgentName` (the three that can be re-run alone) is unchanged.

### `config_versions.kind` (CHECK)
Adds `pipeline_settings`, for the pipeline, timing, communications and skill settings files
(FR-054). Templates use the existing `templates` kind. The same value is added to the kind check of
`analysis_run_config_versions`.

### `case_stage_records` (new)
| Column | Type | Notes |
|---|---|---|
| pipeline_run_id | FK `analysis_runs`, null | null when written by a refresh outside a pass |
| stage | enum | `intake`, `documents`, `hardship_reading`, `budget`, `confirmation`, `rules`, `research`, `report` |
| outcome | enum | `done`, `waiting`, `blocked`, `failed` |
| input_fingerprint | char(64) | see research R4 |
| output_run_id | FK `analysis_runs`, null | the auditable output (FR-007) when it is a run |
| detail | jsonb | reason codes and IDs only, never document text; an output that is not a run (loan record, hardship profile, report) is `output: {type, id}` |
| seq | bigint identity | write order, so "newest" is certain within one transaction |
| created_by | FK `users`, null | null for the system |

Current stage status, computed and never stored: `not_started`, `running`, `done`, `out_of_date`,
`waiting` (on a person), `blocked`, `failed`.

```
not_started -> running -> done -> out_of_date -> running
                       -> waiting -> running
                       -> blocked -> running
                       -> failed  -> running
```

### `report_annotations` (new, phase 2)
`report_id`, `section` (`waterfall`, `lender_view`, `borrower_situation`, `options`,
`missing_information`, `compliance_points`, `items_for_human_review`), `text`, `created_by`.

### Report sections (`reports.sections`, jsonb, no migration)
In order: `lender_view`, `borrower_situation`, `options` (list of `{option, status, reason,
passage_ids}`; option and status written by code), `missing_information`, `compliance_points`,
`items_for_human_review`, then `guideline_references`, `facts_to_check`, `scenarios` (each labelled
hypothetical, figures with working), `note`. Reports written before this have no `options` or
`scenarios`.

## Migration 0036 (phase 3): drafts

### `drafts`
`type` (`case_summary`, `missing_document_request`, `borrower_status_update`), `run_id` (an
`lm_communication` run, which its agent runs hang from), `created_by`. One live draft per case and
type.

### `draft_versions`
| Column | Notes |
|---|---|
| draft_id, version | unique together, from 1 |
| origin | `generated`, `edited`, `regenerated` |
| template_id, template_version, settings_version | what was used (FR-054) |
| sections | `[{id, kind: fixed\|list\|facts\|free, title, text, sha256, max_chars}]` |
| facts | `[{ref, value, working}]`: every figure and date a section may contain |
| input_fingerprint | out of date when the current facts differ |
| check_results | `[{section, check, detail, regenerated, flagged}]` |
| created_by | person for edits |

### `draft_actions`
`draft_version_id`, `kind` (`reviewed`, `released`), `by`, `at`.

```
draft -> reviewed -> released
edit, regeneration or changed facts -> new or out-of-date version: reviewed and released no longer apply
```

Release is refused when: not reviewed; a check is unresolved; the version is out of date; a timing
item holds it and has no override; or, for the borrower status update, a needed second review is
missing.

## Migration 0037 (phase 4): case events

### `case_events`
| Column | Notes |
|---|---|
| kind | `application_received`, `application_complete`, `earliest_unpaid_due_date`, `foreclosure_sale_date`, `first_foreclosure_filing` |
| event_date | a date, entered by a person |
| supersedes_id | FK `case_events`, null: a correction |
| reason | required when `supersedes_id` is set |
| recorded_by | FK `users` |

The current value of a kind is the row nothing supersedes. A request for assistance is the
`application_received` event.

## Migration 0038 (phase 5): timing

### `timing_items`
`rule_id`, `rules_version`, `passage_id`, `event_id` FK, `due_date` (null with `not_computed_reason`
when it cannot be computed), `working`, `input_fingerprint`. The newest row per rule is current.

### `timing_actions`
`rule_id`, `timing_item_id` FK, `kind` (`dealt_with`, `hold_override`), `step` (`release`,
`sign_off`, null), `draft_type` (null), `reason` (required), `by`, `at`. An action belongs to one
item: a new due date needs a new action.

Status, computed with the date in use (the case's reference date, else today): `not_computed`,
`open`, `due_soon` (within the configured lead time), `overdue`, `dealt_with`.

## Migration 0039 (phase 6): second review

### `sign_offs` (new columns)
| Column | Notes |
|---|---|
| stage | `first` (default), `second` |
| outcome | `reviewed` (default), `returned`; `returned` needs `stage = second` and a note |
| basis_fingerprint | the effective waterfall the person saw; null for underwriting |
| second_reasons | jsonb `{settings_version, reasons}`, on a first sign-off: why a second review is needed, and the settings that said so |

Review state of the current report version and waterfall, computed:

```
not_reviewed -> reviewed                                  (no second review needed)
not_reviewed -> awaiting_second -> reviewed               (second, different person)
                awaiting_second -> returned -> awaiting_second   (first reviewer signs again)
report version or waterfall changes -> not_reviewed       (earlier records stay, shown as earlier)
```

The report's status is `signed_off` only in state `reviewed`; otherwise `in_review`.

## Rules that span entities

| Rule | Requirement |
|---|---|
| Second reviewer differs from the first reviewer | FR-047 |
| While a second review is outstanding only the first reviewer may change the rule results, the report or a draft | FR-047 |
| No rule uses an unconfirmed judgement | FR-017, SC-002 |
| Only one pipeline pass per case at a time | edge case; a second start returns the running job |
| Underwriters never see these rows; administrators change settings and take no case action | FR-052 |
