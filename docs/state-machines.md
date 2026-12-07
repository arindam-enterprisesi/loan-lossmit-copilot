# Lending Copilot state machines

Everything in the product plan that moves between statuses, including the flows the plan relied on without spelling out every
move. **Open** means not settled yet. Items 1-17 were built on 7 Dec 2026; 18 (policy lab) is not. Where a question was still open, the simplest answer was taken and is marked **As built**: change any of them. Section E lists the statuses that existed before.

## A. Application and underwriting

### 1. Application status (mortgage and personal loan)

Kept in `cases.status`, and nowhere else. Every change goes to `case_status_history` with who, when and why.

| From | To | When |
|---|---|---|
| Draft | Submitted | Borrower submits |
| Submitted | Checking documents | The system starts the checks |
| Checking documents | With our team | The checks finish or fail |
| With our team | More information needed | Admin sends a request |
| With our team | Waiting for your response | Admin sends revised terms (personal loan) |
| With our team | Outcome recorded | Admin records `Proceed` or `Do not proceed` |
| More information needed | Checking documents | The request is closed |
| More information needed | With our team | Admin cancels the request |
| Waiting for your response | With our team | Borrower accepts or does not accept, or Admin withdraws |
| Outcome recorded | With our team | Admin reopens it with a reason |

- While `Outcome recorded` the file is **locked**: no uploads, corrections, reruns, exceptions, revised terms or new memo
  versions.
- Loss mitigation cases record no such outcome and keep their current flow.
- **As built (7 Dec):** A borrower cannot withdraw an application or change answers after submitting. Drafts do not expire.

### 2. Queue lane (personal loan)

- **States:** Information missing, Outside policy, Exceptions to review, No exceptions found.
- **Moves:** code sets it after every policy check. The first that applies wins, in the order above.
- A lane is a result, not a status. Every rule result stays visible on the file.
- **Kept in:** `policy_evaluations`.

### 3. Credit outcome

- **States:** none → `Proceed`, `Do not proceed` or `Refer`.
- **Moves:** an Admin records it, from `With our team` only, after signing off the current memo or report. An open
  information request or revised terms are cancelled or withdrawn first.
- `Refer`: the status does not change and a second Admin records the next outcome.
- `Proceed` or `Do not proceed` locks the file. After reopening, the old outcome is kept and the next one is a new record.
- **Personal loan, before `Proceed`:** no prohibited result; every employer and screening check recorded; every required
  exception reviewed; terms are the requested ones or accepted revised ones.
- **Kept in:** `application_outcomes` (add only).
- **As built (7 Dec):** Staff lists show a referred file as `Referred`. The borrower still sees `With our team`.

### 4. Revised terms (personal loan)

- **States:** scenario → sent → accepted, not accepted or withdrawn. A sent or accepted set can be marked "inputs changed".
  Expiry after 14 days (BB-22) is inactive until confirmed.
- **Moves:** Admin sends or withdraws; borrower accepts or does not. One open set at a time.
- **Before sending:** employer and screening checks recorded; nothing prohibited or `Cannot check`; residual income at or above
  the minimum; exceptions and above-authority files reviewed by a second Admin.
- Acceptance reruns the checks and needs a new memo version. It is not the outcome.
- **Kept in:** `loan_term_proposals`; scenarios in `policy_evaluations`.
- **As built (7 Dec):** If the file changes after terms are sent or accepted, they are marked as changed and `Proceed` is blocked on accepted ones. A new set can be sent after an answer; the newest accepted set is the one used. Revised amounts cannot exceed the request.

### 5. Policy exception

- **States:** raised → reviewed, or returned with a reason → expired.
- **Moves:** one Admin raises it; a second Admin reviews it or returns it to whoever raised it.
- `Proceed` and sending revised terms need every required exception reviewed.
- **Kept in:** `policy_exceptions`.
- **As built (7 Dec):** An expired exception stops counting for sending terms and for `Proceed`. A recorded outcome is not touched.

### 6. Second review above Credit Officer authority

- **States:** not needed, or waiting → done.
- **Moves:** needed when total unsecured exposure is above BBD 20,000 (BB-19); a second Admin does it.
- **As built (7 Dec):** It is the second sign-off on the credit memo, by a different person, who may return it with a note. It counts only for the memo of the file as it is now.

### 7. Employer, sanctions/AML and existing exposure checks

- **States:** not recorded → recorded.
- **Moves:** an Admin records the result with evidence. A sanctions hit is prohibited.
- **Kept in:** `verification_checks`.
- **As built (7 Dec):** `Clear` or `Issue found`, with a note. The newest record of each kind counts. A check does not go out of date by itself.

### 8. Credit memo and report sign-off

- **States:** draft → in review → signed off. A new version starts again.
- **Moves:** drafted on one click; an Admin signs off. Any outcome needs a signed-off current version.
- **Kept in:** `reports`, `sign_offs` (exist today for mortgage).
- **As built (7 Dec):** Yes. A changed file needs a new memo and a new sign-off before an outcome.

## B. Borrower contact and documents

### 9. Information request

- **States:** open → closed, or cancelled.
- **Moves:** Admin sends it (application becomes `More information needed`).
- **Kept in:** `information_requests`.
- **As built (7 Dec):** The borrower closes it with "I have sent it", or an Admin cancels it. An upload alone does not close it.

### 10. Borrower message

- **States:** written → released.
- **Moves:** a person writes and releases it; only then does the portal show it.
- **Kept in:** `borrower_messages`.
- **As built (7 Dec):** No. A released message stays.

### 11. Consent

- **States:** given.
- **Moves:** the borrower accepts the wording, including the credit bureau check.
- **Kept in:** `application_consents`.
- **As built (7 Dec):** Not in this demo.

### 12. Uploaded file: set aside

- **States:** in use → set aside, or replaced by a new file.
- **Moves:** a borrower replaces a file before submitting or when asked again; an Admin sets one aside with a reason.
- The old file is kept and left out of all checks, which rerun. This runs alongside the reading status in section E.
- **Kept in:** `documents`.
- **As built (7 Dec):** It cannot be undone, and a file cannot be set aside while it is being read.

### 13. Automatic processing on submit

- **States:** running → finished or failed.
- **Moves:** the system starts it on submit, and again for a new file or corrected value.
- On failure the application goes to `With our team`, marked `Checks failed`, with a retry for staff. The borrower sees no error.
- **Kept in:** `jobs` (exists today).
- **As built (7 Dec):** Checks run again when reading finishes and whenever staff open the file, so a later change is picked up then.

## C. Hardship

### 14. Hardship request

- **States:** Started, not submitted → loan match confirmed → loss mitigation pipeline.
- **Moves:** the first upload records the received date and starts the compliance clock; a person confirms the loan; the pipeline
  starts by itself and pauses for the hardship to be confirmed.
- **As built (7 Dec):** There is a submit step, but receipt and the clock start at the first upload and staff see the case from then. A hardship case records no outcome, so it stays open; a second case for the same loan is refused at the match step.

### 15. Loan match

- **States:** pending → confirmed, or linked by hand.
- **Moves:** the system matches without telling the borrower; a person confirms.
- **Kept in:** `loan_match_requests`.
- **As built (7 Dec):** An Admin links the loan by its number. A wrong confirmation cannot be undone from the screen.

## D. Access and policy

### 16. User account

- **States:** active ↔ switched off.
- **Moves:** changed in the database; there is no screen. It applies on the next request.
- **Kept in:** `users.is_active`.

### 17. Policy value

- **States:** unset or unconfirmed → confirmed → in force → ended (by its effective dates).
- **Moves:** edited in the versioned files in `backend/config`. An unconfirmed value makes its rules show `Cannot check`.
- **As built (7 Dec):** Yes, the next time the file is opened or changes.

### 18. Policy version (later, policy lab)

- **States:** draft → backtested → signed off → champion → reverted. A challenger runs in shadow.
- **Open:** all of it, in the policy lab's own plan.

## E. Statuses that exist today

| What | States | Kept in |
|---|---|---|
| Document reading | uploaded → processing → type needed or needs review → reviewed; failed | `documents.status` |
| Extracted value | unreviewed → confirmed, corrected or rejected | `fields.review_status` |
| Flag | open → resolved or overridden | `flags.status` |
| Suggested condition | pending → accepted, edited or rejected | `review_conditions.decision` |
| Report | draft → in review → signed off; a second reviewer can return it | `reports.status`, `sign_offs` |
| Loss mitigation stage | done, waiting, blocked or failed | `case_stage_records.outcome` |
| Letter | draft → reviewed → released | `draft_actions.kind` |
| Deadline item | open → dealt with, or hold overridden | `timing_actions.kind` |
| Background work | queued → running → succeeded or failed | `jobs`, `analysis_runs`, `agent_runs` |

The SAP copy has its own statuses, which this plan does not touch.
