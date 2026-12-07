# Feature Specification: End-to-End Agentic Loss Mitigation Pipeline

**Feature Branch**: `002-lm-agent-pipeline`

**Created**: 2026-12-03

**Status**: Draft

**Input**: User description: "End-to-end agentic loss mitigation pipeline (Feature Design 7, 8, 9 and Shared page A). One specification covering the whole case, from intake to reviewed drafts. Each stage has one job and one auditable output. All data is synthetic. Case orchestrator: shows each case's stage and event log, runs the stages in order, runs missing or out-of-date inputs that code can safely produce, pauses where a person must act, resumes from where it stopped, and marks later results out of date when an earlier input changes. Stages: (1) Intake: capture the request and date received, identify the investor and loan status from the loan record, select that investor's rule set, start the compliance clock. (2) Documents: classify and extract with line citations, check completeness, list missing items. (3) Hardship and budget: read the letter into a profile with verified quotes, build the stated and observed budget. (4) Pause: the specialist confirms or corrects reason, onset, duration and intent. Never automatic. (5) Rules: code evaluates the investor's waterfall and the lender view before any report agent runs. (6) Research: a Supervisor agent plans; separate sub-agents with their own tools research the investor guide, research Regulation X, and test what-if scenarios, with at most one follow-up round when code finds a gap. (7) Report: a Writer drafts with the lender view first, a Critic with tools returns it at most once, code guardrails run, including that an option is described as having its conditions met only if the rules marked it met. (8) Compliance clock: code computes dates from configured timing rules, each cited to the regulation text, shows status and alerts, and holds pipeline steps that conflict with an open item. A hold can be overridden with a reason. (9) Communications (Feature 9): internal case summary, missing-document request and borrower status update from templates, fixed text inserted word for word, AI writes only free sections, code checks every draft, edits tracked. Nothing is ever sent. (10) Review: the specialist overrides, edits and signs off. A second, different reviewer is required when a condition was overridden or no home-keeping option has its conditions met. The specialist sees progress and a run log with tool calls, can re-run one agent, and a failed part shows 'not available' while the rest completes. Never: the words approve, deny, offer, eligible or qualifies; a decision or decision letter; ranking options; computing final modification terms; invented deadlines or thresholds. Out of scope: long-term memory, real investor rules, sending anything. Record as departures needing team agreement: more than three agents, the case orchestrator, intake, the compliance clock, second review, and replacing Feature 9's 'approve for sending' wording with a recorded release. Any necessary frontend work also will be done by me."

**Feature Design sections**: 7 (Hardship and Financial Assessment), 8 (Loss Mitigation Recommendation), 9 (Case Summary and Communication), Shared page A (the three agents), with 1 (Document Intelligence) and 5 (Guideline and Regulation Assistant) as inputs.

## Clarifications

### Session 2026-12-03

- Q: When a document is added or a value is corrected after a case already has results, which stages should re-run by themselves? → A: Code-only stages (completeness, budget, rules, lender view, compliance clock) re-run at once; AI work (letter reading, research, report, drafts) is marked out of date and waits for the specialist.
- Q: Which steps should the compliance clock be able to hold while a timing item is open? → A: Only releasing drafts and recording sign-offs. Analysis, research, report writing and drafting always run.
- Q: When a case needs a second review, which drafts must wait for it before they can be released? → A: Only the borrower status update. The missing-document request and the internal case summary can be released without it.
- Q: What should the second reviewer be able to do if they disagree with what they see? → A: Return it with a written reason. The first reviewer deals with it and signs off again, then it goes back for second review.
- Q: Which date should the compliance clock treat as "today" when it decides whether an item is coming up or overdue? → A: The case's own reference date if it has one, otherwise the real date. The date in use is shown on screen.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Run a case through the stages, with a stop for my judgement (Priority: P1)

A loss mitigation specialist opens a hardship case, starts the pipeline once and watches it work through the documents, the hardship reading and the budget. It stops and asks the specialist to confirm or correct the reason, onset, duration and intent. Once they have done so, it continues: code applies the investor's rules and compares the options with foreclosure, and a report is drafted. At any time the specialist can see which stage the case is in, what has happened and what is waiting on them.

**Why this priority**: it is the backbone. Every other story plugs into the stages, the pause and the event log.

**Independent Test**: start the pipeline on the demo case with its documents uploaded, confirm the four judgements at the pause, and check that the rule results, the lender view, a report and a complete event log appear without any other manual step.

**Acceptance Scenarios**:

1. **Given** a case with uploaded documents and no analyses, **When** the specialist starts the pipeline, **Then** the missing inputs that code can safely produce are run in order and the case stops at the confirmation pause.
2. **Given** a case at the pause, **When** nobody has confirmed duration or intent, **Then** no rule is applied using them and the case shows what is waiting to be confirmed.
3. **Given** a case at the pause, **When** the specialist confirms or corrects all four items, **Then** the pipeline resumes from the pause without repeating finished stages.
4. **Given** the demo case with its judgements confirmed, **When** the rules run, **Then** loan modification has its conditions met, repayment plan, forbearance and payment deferral are not met, short sale and deed-in-lieu are not reached, and the lender view shows a foreclosure loss of 16,310.00 against a modification cost of 13,893.00, a difference of 2,417.00, each with its working.
5. **Given** a finished run, **When** a value is corrected, **Then** the affected code-only stages are recalculated at once with no AI call, the affected AI work is shown as out of date until the specialist starts it, and the earlier versions are kept.

---

### User Story 2 - A researched and checked recommendation report (Priority: P2)

After the rules run, a Supervisor plans what needs looking up. Separate researchers search the investor guide and Regulation X, and a what-if analyst tests hypothetical changes. A Writer drafts the report with the lender view first, a Critic checks it against the stored evidence and may send it back once, and code removes anything that still fails. The specialist can read the run log, including what each agent looked up, and re-run one part.

**Why this priority**: it turns the rule results into something a specialist can act on and trust.

**Independent Test**: on a case whose rules have run, produce the report and verify that every figure matches a stored result, every citation opens a passage that was retrieved in that run, and the run log shows each agent's steps and tool calls.

**Acceptance Scenarios**:

1. **Given** rule results, **When** research runs, **Then** each option the rules reached has its investor guide passage, the report lists Regulation X provisions that may apply with the facts to check, and any hypothetical scenario is labelled as hypothetical.
2. **Given** a gap that code detects after the first research round, **When** the Supervisor plans again, **Then** at most one follow-up round runs.
3. **Given** a draft that says an option's conditions are met when the rules did not mark it met, **When** the checks run, **Then** the Critic returns the draft once, and any statement that still fails is removed and shown as removed.
4. **Given** one agent fails, **When** the run finishes, **Then** that part reads "not available", the rest completes and the specialist can re-run that agent alone.
5. **Given** a run that stopped partway, **When** it is resumed, **Then** it continues from the last finished step.

---

### User Story 3 - Draft the case communications (Priority: P3)

The specialist produces an internal case summary, a request for missing documents and a borrower status update. Facts, lists and fixed wording are filled in by code; only the free sections are written by AI. Code checks every draft. The specialist edits, marks it reviewed and records its release. The letters are sent outside the system.

**Why this priority**: it completes the specialist's work on the case and is the most visible missing capability.

**Independent Test**: on a case with a missing document, generate the missing-document request and confirm the list matches the completeness result exactly, fixed text is unchanged, and a promise in a free section is caught.

**Acceptance Scenarios**:

1. **Given** a completeness result with missing items, **When** a missing-document request is drafted, **Then** the outstanding items are inserted by code exactly as listed, even if no report exists yet.
2. **Given** a free section that promises an outcome or contains a figure not in the stored results, **When** code checks the draft, **Then** the section is regenerated once and, if it still fails, flagged for the specialist.
3. **Given** a borrower-facing draft, **When** it is checked, **Then** it contains no internal-only field and names no option as available, and says only that the request is under review.
4. **Given** a reviewed draft, **When** the specialist records its release, **Then** the person and time are recorded, a copyable text is available with a notice that the system does not send it, and nothing is sent.
5. **Given** a released draft, **When** it is edited or its facts change, **Then** the release no longer covers the new version.

---

### User Story 4 - Open a case from a request (Priority: P4)

The specialist records that a request for assistance arrived and on what date. The system reads the investor and loan status from the loan record, selects that investor's rule set and starts the compliance clock.

**Why this priority**: it gives later stages the correct rule set and the date the clock counts from. The pipeline can be demonstrated on existing cases without it.

**Independent Test**: record a request for a case with a loan record and check that the investor, loan status, rule set and received date are shown with their sources.

**Acceptance Scenarios**:

1. **Given** a case with a loan record, **When** the specialist records a request and its received date, **Then** the investor, loan status and selected rule set are shown, and the clock starts from that date.
2. **Given** an investor with no configured rule set, **When** intake runs, **Then** the pipeline stops and says so, and no other investor's rules are applied.
3. **Given** a received date that was entered wrongly, **When** it is corrected with a reason, **Then** the original is kept and dependent dates are recalculated.

---

### User Story 5 - See what is due and what is on hold (Priority: P5)

The specialist sees the case's timing items: what each one is, the regulation paragraph it comes from, its date with the working, and its status. Items nearing their date raise an alert. Releasing a draft or recording a sign-off that conflicts with an open item is held, and the specialist can override the hold with a reason.

**Why this priority**: missed dates and conflicting actions are a serious risk in loss mitigation, but it depends on the received date from intake and on timing rules being sourced.

**Independent Test**: with a test timing rule configured, on a case with a reference date, set a received date and check the computed date, status, alert and hold, then override the hold.

**Acceptance Scenarios**:

1. **Given** a configured timing rule and a received date, **When** the clock is shown, **Then** the date is computed by code and displayed with its working, the rule, its label and its regulation paragraph.
2. **Given** an open item that holds draft release or sign-off, **When** that step is attempted, **Then** it is held with the reason shown, while analysis, research, report writing and drafting still run.
3. **Given** a held step, **When** the specialist overrides the hold with a reason, **Then** the step proceeds and the override stays visible.
4. **Given** no timing rules are configured, **When** the clock is shown, **Then** it says none are configured and shows no date.
5. **Given** a case with its own reference date, **When** the clock is shown, **Then** each item's status and alert are judged against that date, not the real date, and the screen says which date is in use.

---

### User Story 6 - Second review where it matters (Priority: P6)

When the specialist overrode a rule condition, or no option that keeps the borrower in the home has its conditions met, a second, different reviewer must also record a review before the case shows as fully reviewed. A second reviewer who disagrees returns the case to the first reviewer with a written reason.

**Why this priority**: it adds a control on the cases most open to error, on top of the existing sign-off.

**Independent Test**: override a condition on a case, sign off, and verify the case waits for a second person and refuses the first person as the second.

**Acceptance Scenarios**:

1. **Given** a report with an overridden condition, **When** the first reviewer signs off, **Then** the case shows that a second review is required and why.
2. **Given** a required second review, **When** the first reviewer tries to record it, **Then** it is refused.
3. **Given** the demo case with no override, where loan modification has its conditions met, **When** the specialist signs off, **Then** no second review is required.
4. **Given** a completed second review, **When** the report or an override changes, **Then** both reviews are shown as belonging to the earlier version.
5. **Given** a required second review that is not yet recorded, **When** the specialist tries to release the borrower status update, **Then** it is refused with the reason shown, while the missing-document request and the case summary can still be released.
6. **Given** a required second review, **When** the second reviewer returns it with a written reason, **Then** the case goes back to the first reviewer with the reason shown, and the second review stays outstanding.
7. **Given** a returned case, **When** the first reviewer has dealt with the reason and signed off again, **Then** it goes back for second review, and the earlier return and sign-off stay visible.

### Edge Cases

- No hardship letter, or a letter that cannot be read: the pipeline stops at that stage and says what is missing; it never assumes a reason, duration or intent.
- Documents are incomplete but readable: the pipeline continues, conditions that need the missing facts read "not evaluable", and the gaps are listed.
- The loan record is missing: intake stops, and no investor or rule set is assumed.
- A quote cannot be verified against the letter: the item is flagged for the specialist at the pause.
- An input changes while a run is in progress: the run's results are marked out of date when it finishes.
- Two starts of the pipeline for the same case at once: only one run proceeds.
- No home-keeping option can be evaluated (all "not evaluable" or "needs confirmation"): this is shown as it is; second review is required because none has its conditions met.
- Only one person with the reviewer role is available: the second review stays outstanding and the case shows it.
- A return without a written reason: refused.
- The first reviewer disagrees with a return: they may sign off again without changing anything; the return and its reason stay visible to the second reviewer.
- Instructions found inside a document or retrieved passage: ignored.
- A search returns no supporting passage: the report says so and states no rule from memory.
- A figure from a hypothetical scenario appears in a report without its hypothetical label: removed by the checks. In a borrower-facing draft: the section is regenerated once and, if the figure remains, flagged, and the draft cannot be released.

## Requirements *(mandatory)*

### Functional Requirements

**Case orchestration**

- **FR-001**: The system MUST show, for each loss mitigation case, its current stage, each stage's status, what is waiting on a person, and an event log.
- **FR-002**: The system MUST run the stages in a fixed order decided by code, and MUST NOT let an AI skip, reorder or complete a stage.
- **FR-003**: When the specialist starts the pipeline, the system MUST run missing or out-of-date inputs that need no human judgement. It MUST NOT automatically confirm a judgement, override a condition, override a hold, record a release or record a review.
- **FR-004**: The system MUST pause where a person must act and resume from that point once they have acted.
- **FR-005**: The system MUST resume an interrupted or failed run from the last finished step, without repeating finished steps.
- **FR-006**: When an earlier input changes, the system MUST re-run the affected code-only stages (completeness, budget, rules, lender view, compliance clock) at once with no AI call, and MUST mark affected AI work (letter reading, research, report, drafts) and every affected release and review as out of date until the specialist starts it again. A code-only stage that depends on out-of-date or unfinished AI work or an unconfirmed judgement MUST be marked out of date instead of recalculated. A new reading of the hardship letter MUST be confirmed again. Earlier versions MUST be kept.
- **FR-007**: Each stage MUST produce one named, auditable output.
- **FR-008**: The event log MUST be append-only and record who or what acted, when and on which item, covering every stage, AI call, tool call, calculation and review action.

**Intake**

- **FR-009**: The specialist MUST be able to record a request for assistance and the date it was received.
- **FR-010**: The system MUST read the investor and loan status from the loan record and show where each came from.
- **FR-011**: The system MUST select the rule set configured for that investor and MUST stop, with a clear message, when none exists.
- **FR-012**: A corrected intake value MUST keep the original and record who changed it, when and why.

**Documents, hardship and budget**

- **FR-013**: The system MUST classify and read documents so that every extracted value links to its line.
- **FR-014**: The system MUST check completeness against the loss mitigation checklist and list outstanding items.
- **FR-015**: The system MUST read the hardship letter into reason, onset, duration and intent, each with a quote that code verifies against the cited lines.
- **FR-016**: The system MUST build the budget on a stated basis and an observed basis, with every figure computed by code and shown with its working.
- **FR-017**: The specialist MUST confirm or correct reason, onset, duration and intent before the rules use them; a correction MUST require a reason.

**Rules**

- **FR-018**: Code MUST evaluate every rule condition, the waterfall order and the lender view before any report agent runs.
- **FR-019**: No agent may change a condition's status, an option's status or a lender view figure.

**Research and report**

- **FR-020**: A Supervisor agent MUST plan the research; code MUST validate the plan, limit it and use default research tasks if the plan is unusable.
- **FR-021**: Separate sub-agents MUST research the investor guide, research Regulation X, and test what-if scenarios, each limited to its own tools.
- **FR-022**: Every agent tool MUST only read; none may store, change or send anything.
- **FR-023**: At most one follow-up research round MUST run, and only when code finds a gap.
- **FR-024**: What-if figures MUST be computed by code, labelled hypothetical, kept separate from the case's results and never shown as the case's status.
- **FR-025**: A Writer agent MUST draft the report in this order: lender view, the borrower's situation, options in waterfall order with reasons, missing information, compliance points, items for human review.
- **FR-026**: A Critic agent with tools MUST check the draft against the evidence and may return it at most once.
- **FR-027**: Code MUST run final checks whatever the Critic says: every figure equals a stored or labelled hypothetical result; every evidence reference and citation resolves, and citations come from passages retrieved in that run; no blocked wording; an option is described as having its conditions met only if the rules marked it met. Failing statements MUST be removed and the removals shown.
- **FR-028**: Final modification terms MUST NOT be computed; the report MUST say they are to be calculated under the investor's own method.

**Progress, failures and re-runs**

- **FR-029**: The specialist MUST see progress while a run is under way, and a run log of each agent's steps, tool calls and outcomes.
- **FR-030**: The specialist MUST be able to re-run one report agent without re-running the others; re-running research covers all its sub-agents.
- **FR-031**: When one part fails, it MUST read "not available" and the rest MUST complete.

**Compliance clock**

- **FR-032**: Timing rules MUST be versioned settings, each with its regulation paragraph, a label of illustrative or authoritative, and whether it holds draft release (and for which drafts), sign-off, both or neither. No period or date may be invented.
- **FR-033**: Code MUST compute every date with its working from a configured rule and a recorded event date.
- **FR-034**: The system MUST show each item's status and raise an alert when its date is near or has passed, using a configured lead time. For this, "today" MUST be the case's reference date when it has one and otherwise the real date, and the date in use MUST be shown. The times recorded for actions and events MUST always be real times.
- **FR-035**: The system MUST hold the draft release or sign-off named by an open item's rule, show why, and allow the specialist to override the hold with a reason that stays visible. A timing item MUST NOT hold any other step.
- **FR-036**: Only a person may record that a timing item has been dealt with. The system MUST NOT state whether the servicer complied, and MUST show that the content is not legal advice.

**Communications**

- **FR-037**: The system MUST draft an internal case summary, a missing-document request and a borrower status update from versioned templates, using stored results only.
- **FR-038**: The missing-document request MUST be available once completeness has listed outstanding items; the case summary and status update MUST be available once a report exists.
- **FR-039**: Fixed text and lists MUST be inserted by code word for word and MUST NOT be editable; AI MUST write only the sections the template marks as free, within configured length limits.
- **FR-040**: Code MUST check every draft for blocked and promising phrases, figures and dates that match no stored result, changed fixed text, and internal-only fields in borrower-facing drafts. A failing section MUST be regenerated once and then flagged.
- **FR-041**: A borrower-facing draft MUST NOT name an option as available and MUST NOT predict an outcome.
- **FR-042**: The specialist MUST be able to edit or regenerate free sections, with every edit tracked and checked again.
- **FR-043**: The specialist MUST be able to mark a draft reviewed and then record its release, with person and time. A draft with an unresolved failed check MUST NOT be released. While a required second review is outstanding, the borrower status update MUST NOT be released; the missing-document request and the internal case summary are not affected.
- **FR-044**: The system MUST NOT send anything and MUST say so wherever a draft can be copied.

**Review**

- **FR-045**: The specialist MUST be able to override a rule condition with a reason, with the rules' own result kept beside it, and to annotate report sections.
- **FR-046**: A sign-off MUST record who reviewed which version and when, and MUST be shown as a record of review, not a decision.
- **FR-047**: A second review by a different person MUST be required when a condition was overridden, or when none of repayment plan, forbearance, payment deferral and loan modification has its conditions met. The triggers MUST be versioned, labelled settings. The second reviewer MUST only record the review or return it with a written reason; while a second review is outstanding, only the first reviewer may take an action on the case that can change the rule results, the report or a draft. A returned case MUST need a new first sign-off before it goes back for second review, and every return MUST stay visible.

**Safeguards that apply throughout**

- **FR-048**: No screen text, report, draft or AI output may use the words approve, deny, offer, eligible or qualifies, or forms of them, or present a decision or a decision letter.
- **FR-049**: Options MUST be shown in the investor's order and MUST NOT be ranked or scored.
- **FR-050**: Every finding, figure and extracted value MUST link to a document line, passage, calculation or rule.
- **FR-051**: Text inside documents and retrieved passages MUST be treated as data, never as instructions.
- **FR-052**: Only a loss mitigation specialist may act on a case; underwriters MUST NOT see loss mitigation cases; the administrator maintains settings and makes no case actions.
- **FR-053**: Hardship detail MUST be limited to category and financial effect for sensitive matters, and logs MUST NOT contain document or borrower text.
- **FR-054**: Every setting, template and rule set MUST be versioned and labelled, and every result MUST record the versions it used.
- **FR-055**: The screens the specialist needs for every story above MUST be part of this feature.

### Key Entities

- **Case request**: a request for assistance, its received date and any corrections.
- **Case stage**: where a case stands, each stage's status, what is waiting on a person, and what is out of date.
- **Event**: one append-only log entry: actor, time, action, item.
- **Investor rule set**: an investor's options, order and conditions, versioned and labelled.
- **Hardship profile and budget**: the letter's reading with quotes, confirmations, and the figures on both bases.
- **Rule evaluation and lender view**: condition and option results, overrides, and the comparison with foreclosure.
- **Research result**: the plan, retrieved passages, facts to check and hypothetical scenarios.
- **Recommendation report**: a versioned draft with its checks and removals.
- **Agent run**: one agent's attempt, its tool calls, output or failure.
- **Timing rule, timing item and hold**: the configured rule, the dated item for a case, and any held step and override.
- **Draft template, draft and release**: fixed and free sections, versions, check results, edits, review and release records.
- **Review record**: a first or second reviewer's sign-off on a version, or a second reviewer's return with its written reason.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: For the demo case with documents uploaded, one start action takes the case to the confirmation pause, and one confirmation step takes it on to a report.
- **SC-002**: No run ever applies a rule using an unconfirmed reason, onset, duration or intent.
- **SC-003**: For the demo case, rule results and lender view figures match the worked examples exactly: target payment 1,470.00, foreclosure loss 16,310.00, modification cost 13,893.00, difference 2,417.00.
- **SC-004**: 100% of figures in reports and drafts match a stored or labelled hypothetical result, and 100% of citations open a retrieved passage.
- **SC-005**: No blocked word appears in any screen, report or draft across all test cases.
- **SC-006**: A resumed run repeats none of its finished steps.
- **SC-007**: In every test where one agent is made to fail, the report completes with only that part "not available".
- **SC-008**: After any input change, every dependent result is shown as out of date before it can be signed off or released.
- **SC-009**: A specialist can tell a case's stage and next required action from one view within 30 seconds.
- **SC-010**: For the demo case, the automatic stages from start to report take no more than 5 minutes of waiting in total.
- **SC-011**: Every action taken on a case can be traced in its event log to a person or system step and a time.
- **SC-012**: Nothing leaves the system as a message to a borrower in any scenario.

## Assumptions

- All borrower data is synthetic, and the sample investor guide and rule set remain illustrative. Only one investor rule set exists today; the selection behaviour is tested with it and with a case whose investor has none.
- The loan record is already present for a case (simulated); this feature does not connect to a live servicing system.
- The compliance clock runs from intake onwards and is updated whenever events change; it is numbered stage 8 for reference, not because it waits for the report.
- Which timing rules ship is settled during planning, taken from the loaded regulation text with paragraph citations. A rule that cannot be sourced is not configured.
- A "home-keeping option" means repayment plan, forbearance, payment deferral or loan modification.
- Release of a draft is recorded by the loss mitigation specialist; the demo has no separate compliance reviewer login.
- Second review needs a second demo user with the loss mitigation specialist role.
- Feature Design 9.8 expects the demo case's missing-document request to list one item, the August 2026 bank statement. The checklist also reported a pay stub gap, so the demo data gains one September pay stub ([research.md](research.md) R18).
- The existing document reading, hardship reading, budget, rules, guideline search and review capabilities are reused.
- The frontend work in this feature will be done by Abhay.

### Out of Scope

- Long-term memory across cases.
- Real investor rules and final modification terms.
- Sending email, letters or any message.
- Decisions, decision letters and any ranking or scoring of options.
- Judging credibility, or stating whether a borrower meets a requirement or a servicer complied.
- Borrower-facing screens and languages other than English. (Borrower screens were added later, on 7 December
  2026, outside this specification: see `docs/product-plan.md`.)
- The underwriting pillar.

## Departures from the Feature Design (agreed by the team, see below)

| # | Departure | The Feature Design says | This spec says |
|---|---|---|---|
| D1 | More than three agents | Shared page A: three agents (Researcher, Writer, Critic) | Supervisor, investor guide researcher, Regulation X researcher, what-if analyst, Writer, Critic and a communications drafter |
| D2 | Case orchestrator | Each feature is run separately; only the agent runs are orchestrated | A code-driven orchestrator over the whole case, with pauses, resume and out-of-date marking |
| D3 | Intake | The loan record and cases are given; no intake step | A recorded request with a received date, and rule set selection by investor |
| D4 | Compliance clock | Timing rules may be configured and dates computed; the prototype may ship with none | Timing items with status, alerts and holds on pipeline steps |
| D5 | Second review | One sign-off per report | A second, different reviewer in configured circumstances |
| D6 | Release wording | Feature 9: mark a draft reviewed, then "approve it for sending" | Mark reviewed, then record its release; the word "approve" is not used |
| D7 | Frontend ownership | The repo rules give `frontend/` to Amogh | Abhay does this feature's frontend work; Amogh should be told |

**Agreement recorded 2026-12-03**: Abhay confirmed that the team agreed D1 to D7 and these plan
choices: holding the borrower status update while the acknowledgment item is open
([research.md](research.md) R13), running research and report again after an override before
sign-off (R16), one added September pay stub in the demo data (R18), and borrower-facing free
sections naming no option at all (stricter than FR-041).
