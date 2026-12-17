# Mortgage copilot: Functional Specification (FSD)

**Product:** AI Copilot for Mortgage (United States, USD)
**Covers:** Mortgage onboarding · Mortgage underwriting · Mortgage loss mitigation
**Describes:** what is built, as of 9 December 2026. Linked guideline passages, the case trail and monitoring were added on 16 December 2026.
**Technical design:** [tsd-mortgage-copilot.md](tsd-mortgage-copilot.md)
**Sister documents:** [fsd-personal-banking-copilot.md](fsd-personal-banking-copilot.md) · [fsd-document-intelligence.md](fsd-document-intelligence.md) (how documents are read) · [feature-design.md](feature-design.md) (the original design) · [fsd-policy-lab.md](fsd-policy-lab.md)

All borrowers, documents, investors and guidelines in the demo are synthetic or illustrative. No limit in this document
is a real lender's, investor's or agency's requirement.

## How to read this document

Each part of the product has the same shape: **who uses it → what they see → what the system does by itself → what a
person must do → what can go wrong**. Tables carry the facts; short sentences carry the reasons. If you only have five
minutes, read sections 1, 2, 5 and 12.

## 1. Purpose

The mortgage copilot helps a bank's mortgage staff and its borrowers in three situations.

| Part | Situation | The copilot helps by |
|---|---|---|
| **A. Onboarding** | A person wants a new mortgage, or help with a mortgage they are struggling to pay | Letting the borrower apply and upload documents themselves, checking the files as they arrive, and showing staff a ready file |
| **B. Underwriting** | A new mortgage application is on the desk | Reading the documents, working out income, assets, debts and credit, answering guideline questions, and drafting a report with conditions for a person to review |
| **C. Loss mitigation** | A borrower has fallen behind on a loan the bank services | Reading the hardship letter, building the budget, testing the investor's rules option by option, comparing cost against foreclosure, and drafting a report and letters for a person to review |

**The copilot never makes a decision.** It reads, calculates and drafts. A person reviews every report, decides every
condition, and records every outcome.

### 1.1 The four rules behind every screen

| # | Rule | What it means in practice |
|---|---|---|
| 1 | Code does all arithmetic | Every sum is worked out by program code, never by the AI. Each figure has a "Show working" view |
| 2 | Every finding links to evidence | A figure or finding points to a document line, a guideline passage, a calculation or a rule |
| 3 | People make every decision | No screen says "approve", "deny", "offer", "eligible" or "qualifies". A sign-off means "a person read this", not "this is decided" |
| 4 | No invented thresholds | Every limit lives in a versioned settings file and is labelled `illustrative` or `authoritative` |

Two more rules protect the data: **document text is data, never instructions** (a document that says "ignore your
rules" is ignored), and **corrections never overwrite** (the original value stays beside the change, with who, when and why).

### 1.2 In scope

- Borrower portal for a mortgage application and for a hardship request.
- US mortgage underwriting for a salaried ("wage earner") borrower: documents, income, assets and liabilities, credit,
  guideline questions, the underwriting report, conditions, sign-off, outcome recorded by a person.
- Loss mitigation for a loan with a servicing record: hardship reading, budget, investor rules, lender view,
  recommendation report, second review, compliance dates, drafted letters.
- A combined dashboard and a read-only chat for staff.

### 1.3 Out of scope

- Anything that sends a message, email or letter. The system produces text for a person to copy.
- Self-employed, retired or other income types for underwriting (only the wage earner checklist exists).
- Loan agreements, closing, payout, servicing transactions.
- Final modification terms. The report says "to be calculated under the investor's own method".
- Real credit bureau, bank or payroll connections. The credit report is a document a person supplies.
- Telling the borrower whether their details matched a loan (never shown, by design).
- Withdrawing a hardship request in the portal.

## 2. Words used

| Word | Meaning |
|---|---|
| Case | One borrower's file. References: `LP-0001` (mortgage purchase), `LM-0001` (loss mitigation) |
| Pillar | The workflow a case belongs to: *loan processing and underwriting* (pillar 1) or *loss mitigation* (pillar 2) |
| Admin | The one staff role in the demo. Two accounts exist (`admin`, `admin2`) so a second person can review |
| Dossier | A summary of a case made by code (stored figures with working, open flags, missing checklist items). The AI agents read this, never the borrower's documents |
| Flag | A warning raised by code, for example "figures do not add up". Flags are never decisions |
| DTI | Debt-to-income ratio: monthly debts, including the new housing payment, divided by gross monthly income |
| Candidate income | The monthly income the code works out from the documents. The underwriter decides the qualifying income |
| Funds to close | Cash needed to complete the purchase |
| Condition | Something to be done before the loan can go ahead, suggested by the report and decided by a person |
| Sign-off | A record that a person reviewed a report version. Not a decision |
| Outcome | `Proceed`, `Do not proceed` or `Refer`, recorded by a person after sign-off. The system never states one |
| Arrears | Missed payments still owed |
| Delinquent | Behind on payments |
| Hardship | The event that stopped the borrower paying as agreed |
| Investor | The owner of a loan, who sets the rules for which options may be considered |
| Waterfall | The investor's fixed order for testing loss mitigation options |
| Lender view | A simplified comparison of an option's cost with the loss from foreclosure |
| Regulation X | The US rule on servicer duties towards borrowers in difficulty (12 CFR 1024.41). The demo holds a paraphrase, not the legal text |
| Pipeline | The ordered steps that take a loss mitigation case from documents to report |
| Compliance clock | Dates worked out by code from dates a person recorded, with alerts. Not legal advice |

## 3. What the three parts share

```
                     ┌───────────────────────────────────────────────┐
  Borrower portal ──►│  Case + documents + audit trail               │
  (/apply)           │  Document intelligence (read, check, review)  │
                     │  Calculations with working                    │
  Staff screens ────►│  Guideline library and assistant              │
                     │  AI agents (read stored results only)         │
                     │  Sign-off, outcome, audit                     │
                     └───────────────────────────────────────────────┘
```

| Shared capability | What it does | Where it is described |
|---|---|---|
| Document intelligence | Turns an uploaded PDF or image into checked values, each tied to a line on a page | [fsd-document-intelligence.md](fsd-document-intelligence.md), summary in section 6.3 |
| Calculations | Money and ratios in exact decimal arithmetic; each result stores its working and evidence | Section 7 |
| Flags | One list of every warning from every feature | Section 7.8 |
| Guideline assistant | Answers a question only from cited passages of the guideline library | Section 7.7 |
| Agents | A supervisor, researchers, a what-if analyst, a writer and a critic, all read-only | Sections 7.9 and 8.8 |
| Review and sign-off | A person accepts, edits or rejects, then signs off | Sections 7.9, 7.10, 8.9 |
| Audit | An append-only record of uploads, AI calls, calculations, reviews and outcomes | Section 12 |
| Dashboard and chat | One card per product; read-only questions across all cases | Section 11 |

## 4. Roles

| Role | Who | What they do | Signed in as (demo) |
|---|---|---|---|
| Borrower | The applicant | Applies, uploads, sees status and released messages only | Their own login, made at `/apply` |
| Admin | Bank staff (stands in for the underwriter and the loss mitigation specialist) | Everything on the staff side, with permissions below | `admin`, `admin2` |
| Second reviewer | A different Admin | Reviews when a loss mitigation recommendation needs a second person | `admin2` if `admin` was first |
| Compliance reviewer | Bank compliance | Owns wording of letters and Regulation X points. **Not a role in the app** | — |
| Investor | The loan's owner | Sets option rules. **Not a role in the app**; its rules are a settings file | — |

Roles also exist for `underwriter` and `loss_mitigation`, with permissions defined but no demo accounts. Routes ask
for a **permission** (for example `underwriting.review`, `loss_mitigation.act`, `staff.access`), not a role name.
The role is read from the database on every request, so a role change or a switched-off account works at once.
Borrowers hold no staff permission and are refused on every staff route.

## 5. End-to-end journeys

### 5.1 Underwriting (a new mortgage)

```
BORROWER    Create account → choose Mortgage → answer questions → consent → upload documents → submit
SYSTEM      read each document → check it → status "With our team" → completeness check runs
ADMIN       add bank-supplied items (credit report, new housing payment, funds to close)
            → enter the loan scenario → run income analysis → run assets and liabilities
            → (credit analysis runs by itself when needed) → ask guideline questions
            → run the underwriting copilot → decide each condition → sign off
            → record Proceed / Do not proceed / Refer
BORROWER    sees only the status and any released message
```

### 5.2 Loss mitigation (a borrower behind on payments)

```
BORROWER    Create account → "Help with my mortgage payments" → loan number, date of birth, ZIP
            → describe the hardship → upload four documents (counts as received at first upload)
SYSTEM      quietly matches the loan (never tells the borrower)
ADMIN       confirms the loan match (or links by number) → records dates → starts the pipeline
PIPELINE    intake → documents → hardship letter read → budget → PAUSE: a person confirms
            → rules and lender view → agents research → report
ADMIN       reviews, may override a condition (with reason), signs off
            → second, different Admin reviews if triggered
            → drafts letters, reviews, records release → copies the text and sends it outside the system
```

## 6. Part A: Mortgage onboarding

**Where:** `/apply` (borrower portal). Staff cases are created from the staff side or already loaded as demo data.

### 6.1 Screens

| Screen | Shows | Actions |
|---|---|---|
| Sign-up (`/apply/register`) | Email, name, password (8 characters or more) | Create account. No email check in the demo |
| Home (`/apply`) | The borrower's applications; the choices *Personal loan*, *Mortgage*, *Help with my mortgage payments* | Start an application, open one |
| Application (`/apply/{case}`) | The form, the consent wording, the document list with what is still needed, messages released by staff, the status | Save answers, give consent, upload, replace a file, submit, answer a request, withdraw |

The borrower never sees flags, scores, ratios, AI text, rule results or bank-supplied documents.

### 6.2 What a mortgage borrower is asked

| Question | Required to submit? |
|---|---|
| Full name | Yes |
| Date of birth | Yes |
| Home address | Yes |
| Employer | Yes |
| Date the job started | Yes |
| Monthly pay before deductions (USD) | Yes |
| Property value or price (USD) | Yes |
| Address of the property | No |
| Loan amount | Yes |
| What the loan is for | Yes |

Two consents are needed: use of the information and documents for the request, and a credit report being obtained.
The wording is demonstration wording, not legal text. First version: salaried borrowers only.

### 6.3 Documents asked for, and what the borrower is told

| Document | What is asked | Who supplies it |
|---|---|---|
| Pay stubs | Covering the last 30 days | Borrower |
| W-2 forms | The last two tax years | Borrower |
| Tax returns (Form 1040) | The last two tax years | Borrower |
| Bank statements | Covering two months | Borrower |
| Credit report | Dated within 120 days | **Bank** (added by staff) |

**What happens to every upload:**

```
Upload (PDF, PNG or JPEG) → file stored unchanged → pages turned into images → text read (or OCR)
→ a model names the document type → a model copies each field with its line → code checks the values
→ a person confirms or corrects (original kept)
```

The portal tells the borrower, in fixed sentences, where each file stands:

| Situation | What the borrower sees |
|---|---|
| Being read | "We are reading this file." |
| Read fine | "Received." |
| Cannot be opened | "We could not read this file. Please send a clearer copy." It does not count |
| Type not recognised | "We could not tell what this is. Please choose what it is." |
| Not a kind we asked for | "Received. We did not ask for this kind of document." |
| The mortgage checklist is only partly met (for example 14 of 30 days of pay stubs) | A warning that names the gap. The borrower may **send anyway** for a person to check |
| Our reader failed | The file counts and the team checks it |

A wrong file can be **replaced** before submitting or when asked again. The old file is kept, left out of every check,
and cannot be removed.

### 6.4 Submit

The portal refuses to submit until: every required answer is given, the loan amount and purpose are given, both consents
are given, every required document is there, and no file is still being read. A partly-met checklist gives a warning, not
a refusal, and "Send anyway" records that the borrower chose to send it as it was.

On submit: the borrower's name and employment type are set on the case, the reference date is today, the status moves
to `Submitted`, then to `Checking documents` (while any file is still being read) or `With our team`. When reading ends,
the completeness check runs by itself. **Nothing else is run automatically for a mortgage**: income, assets and credit
are started by staff (section 7).

### 6.5 What the borrower sees

| Moment | Status shown |
|---|---|
| Filling in the form | `Draft` |
| Submitted, files being read | `Submitted`, `Checking documents` |
| With staff, including a referred file | `With our team` |
| Staff asked for something | `More information needed` |
| Finished | `Outcome recorded` |
| The borrower withdrew | `Withdrawn` (final) |

When staff ask for more, the borrower uploads and presses **"I have sent it"**; the file comes back to the team. An
upload alone does not close a request. A borrower has **one unfinished mortgage application at a time** (unfinished =
not `Outcome recorded` and not `Withdrawn`).

### 6.6 What staff add

After submission staff supply what only the bank has: the credit report (a document), the proposed new housing payment,
and the funds to close (typed into the loan scenario, section 7.4). The borrower is not shown these.

### 6.7 Withdraw

A submitted application can be withdrawn until an outcome is recorded. Withdrawing closes any open information request
and the file is closed to changes. A draft cannot be withdrawn (it can simply be left).

### 6.8 Special cases (onboarding)

| Case | What happens |
|---|---|
| Borrower tries to start a second mortgage while one is unfinished | Refused: continue, finish or withdraw the first |
| Borrower tries to open someone else's application | Not found. The borrower sees only their own |
| A required document is missing | Submit refused, with the missing item named |
| Reader fails on a file | The file counts; staff check it |
| The same file uploaded twice | Both are kept; the checklist counts what is in use |
| Borrower changes an answer after submitting | Not possible in the portal |

## 7. Part B: Mortgage underwriting

**Who:** an Admin. **Where:** the *Loan Processing Copilot* menu (`/underwriting/...`), and the case page (`/files/{case}`).

### 7.1 Screens

| Screen | Shows | Actions |
|---|---|---|
| Dashboard | Cases by status, needing attention, oldest waiting | Open a case |
| Cases | All mortgage cases with status and flags | Open a case |
| Case page | The file and its outcome history | Record an outcome, reopen a locked file |
| Document intelligence | Every document with type, owner, period, flags and summary; the page image beside its values | Upload, confirm the type, confirm or correct a value (with a reason), run completeness |
| Income analysis | Each income component with current period, year-to-date and monthly figure; flags with both values side by side | Run, include or exclude a component with a reason, copy the suggested document requests |
| Assets and liabilities | Loan scenario form, summary strip, each account's transactions with category chips, obligations table, ratios | Enter the scenario, run, reclassify a transaction, include or exclude a debt (reason needed) |
| Credit report | **No screen yet** (menu shows "soon"). The analysis exists and runs automatically when a report needs it | — |
| Guideline assistant | A question box, source set choice, answers with citation markers, the passage beside | Ask, open a citation, mark an answer helpful, not helpful or wrongly cited, attach to a case |
| Underwriting copilot | Run button, progress, the report, findings with evidence, conditions, conflicts | Run, re-run one agent, accept, edit or reject each condition, add one, sign off |
| HITL actions | Every action a person took (reviews, corrections, overrides), filterable | Filter |
| Context settings | Which model does each task; version and label of every setting. For administrators, read-only | — |
| Business chat, Agent governance, Profile | Menu items marked "soon". The working chat is on the staff home page | — |

### 7.2 Step by step

| Step | Action | Screen |
|---|---|---|
| 1 | Set the borrower names, employment type and reference date on the case (demo cases and portal cases already have them) | Case |
| 2 | Upload documents (or use those the borrower sent); confirm unclear types; correct unclear values | Document intelligence |
| 3 | Run the completeness check | Document intelligence |
| 4 | Enter the loan scenario: purpose, occupancy, property value, loan amount, proposed housing payment, funds to close | Assets and liabilities |
| 5 | Run the income and asset analyses. Credit runs by itself when the report needs it | Income analysis; Assets and liabilities |
| 6 | Ask guideline questions as needed | Guideline assistant |
| 7 | Run the underwriting copilot | Underwriting copilot |
| 8 | Accept, edit or reject each suggested condition (a reason is needed to edit or reject); add your own; sign off | Underwriting copilot |
| 9 | After sign-off, record `Proceed`, `Do not proceed` or `Refer` | Case page |

### 7.3 Document checks (code, after the model has copied the values)

The model copies what is printed. Code then does every check. Each flag carries its code, both values and the line.

| Code | Checks |
|---|---|
| `DI-CHK-01` | Earnings lines add up to gross pay |
| `DI-CHK-02` | Gross minus deductions equals the printed net pay |
| `DI-CHK-03` | Pay period start is before its end |
| `DI-CHK-04` | Year-to-date gross is not below the current period's |
| `DI-CHK-05` | Opening balance plus transactions equals the closing balance |
| `DI-CHK-06` | A printed total matches the transactions listed |
| `DI-CHK-07` | The running balance after each transaction is right |
| `DI-CHK-08` | Every transaction falls inside the statement period |
| `DI-W701` | A document says it has N pages and fewer were uploaded |
| `DI-W501`, `DI-W502` | Type unknown, or the chosen type disagrees with the prediction |
| `DI-W601`, `DI-W604`, `DI-W605` | A value is not found in its text, not found at all, or cannot be read as the expected kind |
| `DI-E201`, `E301`, `E401`, `E801` | File unusable, unreadable, unreliable, or a stage stopped (it can be re-run) |

### 7.4 Completeness (the checklist)

Wage earner, purchase file (`pillar1-wage-earner@1`, illustrative):

| Item | Rule |
|---|---|
| Pay stubs | Together cover 30 days |
| W-2s | One for each of the last two tax years |
| Tax returns | One for each of the last two tax years |
| Bank statements | Cover two months for each account |
| Credit report | Dated no more than 120 days before the reference date |

Each item reads `satisfied`, `needs review`, `partial` or `missing`, with a reason in words. A person can override an
item; the computed status stays beside the override. The overall result is `complete`, `incomplete` or `needs review`.

### 7.5 Income analysis

Code groups earnings lines into base pay, overtime, bonus and commission by their wording, then works out monthly
figures.

| Rule | Value (illustrative) |
|---|---|
| Base pay | Rate × regular hours × pay periods per year ÷ 12 (for example 34.50 × 80.00 × 26 ÷ 12 = 5,980.00) |
| Year-to-date average | Year-to-date ÷ periods elapsed × periods per year ÷ 12 |
| Overtime, bonus, commission | Counted only with 24 months of documented history; otherwise excluded and flagged, and the underwriter may include them with a reason |
| Two documents agree | Within 1.00 or 0.5% of the larger figure, whichever is larger |
| Year-over-year drop flagged | Above 5% |

Checks raised: `INC-CHK-01` (tax return wages against W-2 Box 1), `INC-CHK-02` (pay stub employer against W-2 employer),
`INC-CHK-03` (W-2 Box 5 above Box 1, explained or not by Box 12 deferral codes), `INC-CHK-04` (declining or trending
income), `INC-W101` (component excluded for short history), `INC-W102` (year-to-date average against this period),
`INC-W103` (pay period length does not fit the pay frequency), `INC-W104` (pay date and year-to-date disagree on the
period), `INC-W105` (an earnings line could not be grouped).

The result shows **a candidate monthly income, labelled "candidate — qualifying income is determined by the
underwriter"**. The AI may add a possible explanation for a flag, always worded "possible — to be confirmed", and code
removes any figure it was not given.

### 7.6 Assets, liabilities and DTI

The loan scenario is typed in by staff. A model labels each bank transaction with one of 14 categories (payroll deposit,
other income deposit, transfer in, transfer out, housing payment, loan payment, credit card payment, utility,
insurance, everyday spending, overdraft or returned-item fee, other fee, refund, other). A person can change a label (the
original is kept). Code does everything else.

| Item | Rule (illustrative) |
|---|---|
| Documented assets | Balances on the statements |
| Funds to close shortfall | Needed minus documented assets |
| Large deposit | A credit of 1,000.00 or more that is not payroll or a transfer between the borrower's own accounts |
| Recurring debit | Same payee in two or more statement months, amounts within 1.00 |
| Payroll match | Employer in the description, amount within 1.00, date within 3 days of a pay date |
| Debts counted in DTI | Credit report liabilities with a payment above zero, plus recurring bank debits not on the report; current rent not counted on a purchase of a primary residence |
| DTI review level | 43% |

Flags: `AL-W101` large deposit with no source, `AL-W102` overdraft or returned-item fee, `AL-W103` recurring payment not
on the credit report, `AL-W104` payroll deposit matching no pay stub, `AL-W105` assets short of funds to close, `AL-W106`
DTI above the review level, `AL-W107` transactions that could not be labelled.

### 7.7 Credit report analysis and the guideline assistant

**Credit (no screen; runs automatically when the report needs it).** Representative score: middle of three bureau
scores, lower of two, the score itself if there is one. Per account: utilisation of a revolving limit (flag above 30%);
late payments within 24 months; inquiries in the last 120 days, each matched to a new account opened within 30 days or
shown as unmatched. Flags `CR-W101` to `CR-W105`; notes `CR-I101`, `CR-I102`.

**Guideline assistant.** A person asks a question and picks a source set (guidelines, Regulation X, or all). The answer is
short sentences, each with a citation marker that opens the passage with its source, section, version and an
*illustrative* label. Where sources differ (an agency guide and a lender overlay) they are shown side by side. If no
passage supports an answer the screen says "no supporting passage found" and **no model is called**. Answers carry
feedback buttons. Every question and answer is audited.

**Other words and linked passages.** A question may use a common short form ("DTI"); it is searched under the phrase the
guides use. When search finds a passage, the passages linked to it (one that it overrides or implements, for example) are
offered to the answer as well, so a rule and its exception arrive together. The short forms and the links are fixed in
the guideline files; no model changes them when a question is asked. If search finds nothing, nothing is added.

| Library source | What it really is |
|---|---|
| Fannie Mae Selling Guide | A paraphrase of selected sections written for the demo, not Fannie Mae's text |
| Freddie Mac Seller/Servicer Guide | Same |
| Sample lender overlay | Invented |
| Sample Investor A guide | Invented (used by loss mitigation rules) |
| Regulation X, 12 CFR 1024.41 | A paraphrase, not the regulation text |

### 7.8 Flags

Every warning from every feature lands in one list. A flag has a severity (`error`, `warning`, `info`), a code, a
message that says what was compared and decides nothing, and links to the document line, field or analysis it came from.
A flag is `open`, `resolved` or `overridden`; resolving or overriding needs a reason and keeps the original.

### 7.9 The underwriting copilot

**Run:** one click, about a minute. The result is a **draft report for a person**.

| Step | Who | What |
|---|---|---|
| 1 | Code | Runs income, credit and assets first if missing or out of date; builds the dossier and the findings, each with a review priority |
| 2 | Supervisor (AI) | Chooses which findings need research and which helper does it |
| 3 | Guideline researcher and what-if analyst (AI, side by side) | One searches and reads guideline passages. The other re-runs the ratios with one thing changed |
| 4 | Code | A finding with no supporting passage? One follow-up round. Then merges the research |
| 5 | Writer (AI) | Drafts the report from the findings. No tools |
| 6 | Critic (AI + code checks) | Checks the draft against the evidence. At most one redraft |
| 7 | Code | Removes any sentence with a figure it was not given, a passage not retrieved in this run, or decision wording |

**Review priority** is the order to look in, never eligibility: `significant` (funds to close not documented, unsourced
large deposit, DTI above the review level), `attention` (figures that do not add up, income, credit, hardship flags,
missing page, checklist gaps), `information` (everything else).

**The report holds:** key figures; findings by priority, each with its evidence; guideline references; conflicts shown
openly (for example DTI 44.70% against 41.61% with overtime included); missing information; risks; suggested conditions;
what-if scenarios (shown as scenarios computed by code, never as stored results). A part that fails reads "not
available" and the report still completes. One agent can be re-run alone.

**Conditions.** Each suggested condition is `pending` until a person accepts it, edits it (reason required, the agent's
words kept beside the edit) or rejects it (reason required). A person may add their own. **Sign-off** records that a
person reviewed this report version, and notes how many conditions were still pending. A new report version needs a new
sign-off.

### 7.10 Outcome

After a signed-off, current report, a person may record `Proceed`, `Do not proceed` or `Refer` with reasons.

| Rule | Detail |
|---|---|
| Needs | The case in `With our team` (or `Open` for a staff case) and a signed-off report that still matches the file |
| `Refer` | The status does not change; **a different Admin** records the next outcome |
| `Proceed` or `Do not proceed` | The status becomes `Outcome recorded` and the file is **locked**: no uploads, corrections or reruns |
| Reopen | A person gives a reason; the file returns to work and the old outcome is kept |
| Wording | Reasons are checked and decision language the system must not produce is refused |

The extra checks that the personal loan outcome has (notes on each flagged point, conditions marked met) do not apply
to the mortgage in this version.

### 7.11 Worked example: Daniel Reyes (purchase)

| Step | Result |
|---|---|
| Documents | Seven documents read with line citations. The pay stub's printed net pay 2,083.61 against 2,033.61 (gross 3,070.50 minus deductions 1,036.89) raises `DI-CHK-02`. The August statement says "Page 1 of 3" with two pages received (`DI-W701`) |
| Income | Base pay 5,980.00 a month (34.50 × 80.00 × 26 ÷ 12). Overtime 444.41 and bonus 228.34 excluded: 2026 is the only year documented. The W-2 Box 5 gap carries a possible explanation citing Box 12 code D |
| Completeness | Incomplete: pay stubs 14 of 30 days, 2024 W-2 and return missing, a statement page missing |
| Assets | Documented 9,226.32 against 36,500.00 to close: shortfall 27,273.68. A 2,000.00 transfer on 2026-09-22 has no source |
| DTI | Debts 693.00 (the Harbor Retail card comes from the credit report). DTI 44.70%, or 41.61% with overtime counted |
| Credit | Score 705. Northgate card utilisation 36.75% |
| Report | The DTI conflict is shown openly. Six suggested conditions: five accepted, one rejected "not required for this file". Signed off |

### 7.12 Special cases (underwriting)

| Case | What happens |
|---|---|
| A document type cannot be told | A dialog asks which is right. Nothing else is asked |
| A value is corrected | The original is kept; the analysis reruns with no model call; the report is marked out of date |
| The model provider is down | Document reading falls back per settings; analyses still run (they are code); the report shows "not available" for the part that failed |
| An analysis input is missing | The result says "Cannot compute X: Y not found" (an `info` flag), not a guess |
| Run pressed twice | The second answers with the running job; nothing is duplicated |
| File is `Outcome recorded` | Locked until reopened with a reason |
| Underwriter disagrees with a flag | Overrides it with a reason; the flag stays visible as overridden |

## 8. Part C: Mortgage loss mitigation

**Who:** an Admin. **Where:** the *Loss Mitigation Copilot* menu (`/loss-mitigation/...`).

### 8.1 How a case arrives

| Route | What happens |
|---|---|
| Demo data | A case with a loan record (investor, payment, arrears) is seeded |
| Borrower hardship request | See 8.2 |
| SAP replica | A loan record can be built from the replicated SAP tables. The replica holds **no investor**, so such a case stops at rule-set selection |

A hardship case records no outcome, so it stays open. A second open case for the same loan is refused.

### 8.2 The borrower's hardship request

1. Borrower signs up and chooses **Help with my mortgage payments**, giving loan number, date of birth and the property ZIP.
2. Describes what happened, current monthly income and monthly expenses.
3. Uploads four documents: the signed mortgage assistance application, the hardship letter, pay stubs (30 days) and bank
   statements (two months).
4. **The request counts as received at the first upload.** That date is recorded then and starts the compliance clock.
   Staff see the case at once as "Started, not submitted". A person may correct the date (reason needed).
5. The system matches the loan **quietly**. The borrower is never told whether it matched.
6. An Admin confirms the match, or links the loan by its number. Only then is the loan record attached.
7. The pipeline starts by itself and pauses for the hardship to be confirmed.
8. The borrower sees missing items and released letters only, never the report or loan figures.

### 8.3 Screens

| Screen | Shows | Actions |
|---|---|---|
| Dashboard, Cases | As in underwriting | Open a case |
| Pipeline | The eight stages with their state, the intake panel (recorded dates), the event log of the case | Record a date, start or restart the pipeline |
| Document intake | Documents and the completeness checklist | Upload, review values |
| Hardship and budget | The letter beside the profile (reason, onset, duration, intent, each with a quote); consistency checks; the budget with stated beside observed | Confirm or correct each of the four items, adjust a budget line (reason needed) |
| Guideline assistant | As in underwriting; Regulation X questions come from here | Ask |
| Recommendation | The waterfall (option cards in order), the lender view, the report, out-of-date notices, the rule-set banner | Run, override a condition (reason), re-run one agent, add a note to a section, sign off, return |
| Communications | Three draft types, each with fixed sections shaded and free sections editable; the compliance clock beside | Create, edit, regenerate one section, mark reviewed, record release |
| HITL actions, Context settings | As in underwriting | — |

### 8.4 The pipeline

One start runs the steps in order and pauses for the person's confirmations.

| # | Stage | By | What happens |
|---|---|---|---|
| 1 | Intake | Code | Loan record found; the investor named on it picks the rule set. No rule set for that investor = **blocked** (another investor's rules are never used) |
| 2 | Documents | Code | The hardship checklist is run. No readable document, or no hardship letter = blocked |
| 3 | Hardship reading | Model, checked by code | The letter becomes a profile; every quote must be an exact piece of its cited lines |
| 4 | Budget | Code (a model labels bank transactions) | Income, expenses and surplus on two bases: as stated and as observed |
| 5 | Confirmation | **Person** | The pipeline **pauses** until all four items are confirmed |
| 6 | Rules | Code | Each option tested in order; the lender view worked out |
| 7 | Research | Agents | See 8.8 |
| 8 | Report | Agents, then code | See 8.8 |

A stage ends `done`, `waiting` (on a person), `blocked` (something must be provided) or `failed`. When something changes,
only the out-of-date stages run again. After a correction the **code-only stages** (completeness, budget, rules, lender
view, compliance clock) recalculate at once with no model call; research and report show **out of date** until the
pipeline is started again.

### 8.5 Hardship reading and confirmation

The letter is turned into a profile of four items. Each item shows a short quote that links to its line.

| Item | Values |
|---|---|
| Reason | Reduction in income, and the other reasons the letter names |
| Onset | A month and year |
| Duration | Temporary, long-term, unknown (and resolved, where a person confirms it) |
| Intent | Keep the home, or not |

Until a person has confirmed the four items, **duration and intent do not count in the rules**. A confirmation or
correction keeps the original reading beside it with who, when and why.

Consistency checks (flags): `HB-W101` stated against observed spending on a budget line, `HB-W102` pay change against the
hours change in the letter, `HB-W103` the application's reason against the letter's, `HB-W104` the application's intent
against the letter's, `HB-W105` stated income against the pay stubs, `HB-I101` a figure that cannot be worked out.

### 8.6 Budget

| Measure | Basis |
|---|---|
| Gross and net income | Documents |
| Expense lines: Housing (mortgage), Utilities, Food and everyday, Loan payments, Other | **Stated** (the application) beside **observed** (bank statements) |
| Surplus or deficit | Both bases |
| Housing ratio | Housing payment ÷ gross monthly income |
| Liquid assets as a share of arrears | From documents |

A stated and an observed amount are flagged when they differ by more than 10% of the larger or 25.00, whichever is
larger. A person can adjust a line with a reason (for example "one-off"); the measures recalculate. Expenses are
called *stated* or *observed*, never *documented*.

### 8.7 The rules: the waterfall

The investor's rules are a settings file (Sample Investor A, invented). Options are tested in order. **The waterfall
stops at the first option whose conditions are all met**; later options read `not reached`.

| Order | Option | Conditions |
|---|---|---|
| 1 | Repayment plan | Hardship resolved (confirmed); monthly surplus at least arrears ÷ 6 |
| 2 | Forbearance | Hardship temporary (confirmed) |
| 3 | Payment deferral | Hardship resolved (confirmed); surplus of zero or more; 6 or fewer months delinquent |
| 4 | Loan modification | Hardship long-term or unknown (confirmed); intent to keep the home (confirmed); 35% of documented gross monthly income is below the contractual payment |
| 5 | Short sale | Reached only if no earlier option is met |
| 6 | Deed-in-lieu | Reached only if no earlier option is met |

The rules use the **stated** surplus. Each condition shows its result, the values used and the guide passage it cites.
Statuses: `met`, `not met`, `not evaluable` (information missing), `not reached`, `needs confirmation`.

**Override.** A person may override one condition with a reason. The rule result stays beside the override, the
statuses recompute, and an override triggers a second review (8.9).

### 8.8 Lender view and the agents

**Lender view (illustrative settings, code only).** A simplified comparison, not an investor's model:

| Figure | Working |
|---|---|
| Foreclosure claim | Unpaid balance + arrears |
| Net recovery | Property value less the liquidation discount (15%) less foreclosure and carrying costs (24,000.00) |
| Foreclosure loss | Claim − net recovery |
| Payment reduction over 36 months | Monthly reduction × 36 |
| Expected re-default loss | 30% × foreclosure loss |
| Modification cost | Payment reduction + expected re-default loss |
| Difference | Foreclosure loss − modification cost |

**Agents (read stored results only).**

| Agent | Job | Tools |
|---|---|---|
| Supervisor | Plans the research over the items code listed (one per option reached, one per Regulation X topic that applies) | None |
| Investor guide researcher | What each option's rule says | Search and read investor-guide passages; read an option's rule result |
| Regulation X researcher | What the servicer must do | Search and read Regulation X passages; read case facts |
| What-if analyst | Re-runs the investor's rules with duration, intent, surplus or income changed | Re-run rules (hypothetical, stored nowhere); read an option's result |
| Writer | Option reasons and narrative | None |
| Critic | Checks claims, especially "conditions are met" statements | Look up evidence, check wording, read hardship categories, check option claims |

**No words from the hardship letter reach any agent**: only categories, confirmation state, months and line references.

**What code removes from a report:** a figure that is not a stored result; a what-if figure in a sentence that does not
say "hypothetical"; a passage cited that was not retrieved in this run; decision wording; a sentence suggesting that a
recorded value or status be changed; on a case where no one overrode anything, any sentence about an override; a
sentence calling expenses documented; a sentence saying an option's conditions are met when the rules did not mark it
met; a sentence saying an option was not reached when the rules checked it. A last pass reads every text field again
before saving. Removals are listed on the report **without the removed words**.

**Report sections:** waterfall, lender view, borrower situation, options, missing information, compliance points (for
example 12 CFR 1024.41(b) on telling the borrower about missing documents), items for human review. Final terms read "to
be calculated under the investor's own method". Options appear in the investor's order, **never ranked**.

### 8.9 Review, sign-off and second review

```
Report current → First sign-off (records a review)
   ├─ no trigger ───────────────────────────────► reviewed
   └─ a condition was overridden, or no home-keeping option has its conditions met
        ──► awaiting a second, different person ──► records a review ──► reviewed
                                                └──► returns with a reason ──► back to the first reviewer
```

| Stop | When | Ends when |
|---|---|---|
| Out of date | Sign-off or draft release on a report older than the case | Research and report run again, or the draft is rewritten |
| On hold | A compliance clock item holds the sign-off or the release of a named draft | The item is marked dealt with, or the hold is overridden with a reason |
| Second review in progress | Anyone but the first reviewer tries to change results, report or drafts | The second person records a review or returns |
| Second review outstanding | Release of the borrower status update, where a second review is needed | It is recorded |
| Not reviewed / failed checks | Release of a draft | The version is reviewed; the flagged sections are corrected |

A person can also add a **note beside a report section**. The report text itself is never edited.

### 8.10 Compliance clock

Dates are worked out by code from dates a person recorded: request received, application complete, earliest unpaid due
date, foreclosure sale date, first foreclosure filing. The clock never says whether anyone complied.

| Rule | Counted from | Period |
|---|---|---|
| Acknowledge the request and say whether it is complete | Request received | 5 business days (weekends and US federal holidays excluded) |
| Evaluate a complete application and give written notice | Application complete | 30 calendar days |
| Referral to foreclosure not before the limit | Earliest unpaid due date | 120 calendar days |

Items read open, due soon (lead time 3 days) or dealt with. Some items **hold** a step (release of the borrower status
update, for example) until a person marks the item dealt with or overrides the hold with a reason. The holidays list
covers 2026 and 2027; a date counted across an unlisted year is **not computed**. The periods come from a paraphrase of
Regulation X; the holds are an illustrative workflow choice. **Not legal advice.**

### 8.11 Communications

Three drafts per case, from versioned templates: **case summary** (internal), **missing document request** and
**borrower status update**.

| Part | Done by |
|---|---|
| Fixed text, lists, figures | Code (shaded, locked) |
| Free sections | The drafter (AI), in one call with no tools |
| Checks | Code: no decision words, no promises, no unmatched figures or dates, and for borrower drafts no internal fields, option names or what-ifs. A failing section is written once more, then flagged |
| Edit, review, release | A person. Release **records** that the text was copied for sending; the system sends nothing. A release covers one version of the text and facts |

### 8.12 Worked example: Angela Whitfield

| Fact | Value |
|---|---|
| Unpaid principal | 212,400.00 |
| Monthly payment | 1,720.00 |
| Arrears (August to October) | 5,160.00 |
| Hardship | Employer cut hours from 40 to 30 a week in July 2026 |

| Step | Result |
|---|---|
| Completeness | One item missing: the August 2026 bank statement |
| Letter | Reason: reduction in income. Onset: July 2026. Duration: unknown. Intent: keep the home. Each with a verified quote |
| Budget | Gross 4,200.00; net 3,350.00. "Other" spending stated 200.00, observed 410.00 (flagged). Deficit 70.00 stated, 280.00 observed. Housing ratio 40.95% (30.71% before the cut). Liquid assets 640.25 cover 12.41% of arrears |
| Rules | Repayment plan not met (surplus −70.00 below 860.00 needed). Forbearance not met. Payment deferral not met. **Loan modification: conditions met** (target payment 35% × 4,200.00 = 1,470.00 is below 1,720.00). Short sale and deed-in-lieu not reached |
| Lender view | Claim 217,560.00; net recovery 201,250.00; foreclosure loss **16,310.00**; modification cost 13,893.00 (9,000.00 + 4,893.00); difference 2,417.00 |
| Communications | A request listing the August statement; a status update saying only that the request is under review. A person reviews and releases each |

### 8.13 Special cases (loss mitigation)

| Case | What happens |
|---|---|
| Wrong loan details in the request | Nothing is attached; the borrower is told nothing |
| Second case for a loan that has an open one | Refused at the match step |
| Investor not in the settings | Pipeline **blocked** at intake |
| No hardship letter | Blocked at documents |
| Hardship not yet confirmed | Pipeline waits; options needing duration or intent read `needs confirmation` |
| A date is corrected | Needs a reason; the old row stays; dependent dates recompute |
| An agent fails | That part reads "not available"; it can be run again alone |
| A stage's inputs unchanged | The stage is skipped on restart |
| Sign-off while on hold | Refused with the hold named |

## 9. Where AI is used

| Task | AI does | Code does | A person does |
|---|---|---|---|
| Name a document's type | Picks one from the registry, citing lines | Validates the type; falls back to "choose" | Confirms when unsure |
| Read a document | Copies each field as printed, with line IDs | Normalises amounts and dates; runs every arithmetic check; raises flags | Confirms or corrects |
| Label transactions | One of 14 categories per line | Every total, deposit test and ratio | Reclassifies |
| Explain an income flag | Offers a "possible — to be confirmed" explanation | Rejects any figure not given | Reads it |
| Read the hardship letter | Builds the profile with short quotes | Verifies each quote against its lines | Confirms the four items |
| Answer a guideline question | Short sentences citing retrieved passages | Retrieval, ranking, cut-offs; removes any sentence whose citation, quote or figure fails | Asks, judges, gives feedback |
| Underwriting report | Supervisor, researchers, what-if analyst, writer, critic | Findings, snapshot, priority, final checks | Decides each condition, signs off |
| Loss mitigation report | Same shape | Every rule, the waterfall, the lender view, final checks | Confirms, overrides, signs off |
| Case drafts | Writes free sections | Fixed text, figures, checks | Edits, reviews, releases |
| Staff chat | Chooses look-ups, words the answer | Counts, fetches, checks every figure and case reference | Asks, judges |

Rules for all AI text:

- A sentence with a figure or ID that code did not give is removed.
- Decision wording is removed.
- Text inside documents is data, not instructions.
- If the AI is unavailable, figures and rules still appear and the words read "not available".
- Logs hold IDs, task names and token counts, never document text. (When tracing is switched on, full prompts go to the
  tracing service: see the TSD.)

The AI never calculates a result, never changes a rule outcome and never records anything as a person's decision.

### 9.1 Watching the AI

This is for the team that runs the system, not for reviewers: nothing here appears on the product's screens, and it
works only while tracing is switched on.

| What | How |
|---|---|
| Each report, draft, chat answer and policy lab job | Scored by the code checks: how much was removed, how much for decision wording or an unconfirmed figure, and whether an AI step failed |
| Charts and alerts | Built by hand in LangSmith from [monitoring.md](monitoring.md); thresholds illustrative |
| Live model tests | Run weekly and on demand in CI, once set up; they never block a change |

The scores say what the checks caught. They do not say a report is good, and they are never shown as an outcome.

## 10. Statuses

### 10.1 Application status (borrower-visible flow)

| From | To | When |
|---|---|---|
| Draft | Submitted | Borrower submits |
| Submitted | Checking documents | The system starts the checks |
| Checking documents | With our team | The checks finish or fail |
| With our team | More information needed | Admin sends a request |
| With our team | Outcome recorded | Admin records `Proceed` or `Do not proceed` |
| More information needed | Checking documents | The request is closed |
| More information needed | With our team | Admin cancels the request |
| Submitted, Checking documents, With our team, More information needed | Withdrawn | Borrower withdraws |
| Outcome recorded | With our team | Admin reopens it with a reason |

A staff-created case starts as `Open`. Loss mitigation cases record no outcome and keep their own stage flow.

### 10.2 Other states

| What | States |
|---|---|
| Document reading | uploaded → processing → type needed or needs review → reviewed; failed |
| Extracted value | unreviewed → confirmed, corrected or rejected |
| Flag | open → resolved or overridden |
| Suggested condition | pending → accepted, edited or rejected |
| Report | draft → in review → signed off (a second reviewer may return it) |
| Loss mitigation stage | done, waiting, blocked, failed |
| Letter | draft → reviewed → released |
| Background work | queued → running → succeeded or failed |

## 11. Dashboard and chat

- **Dashboard:** one card per product (cases by status, needing attention, oldest waiting) and recent cases from both.
  USD and BBD are never added together.
- **Chat (staff home):** read-only questions about the portfolio or one case, for example "how many cases are
  with our team?". Code fetches and counts; the model words the answer; every figure and case reference must come from a
  look-up; each answer links to its case. Decision wording is removed. Mortgage guideline questions stay with the
  Guideline assistant. Conversations are kept for the person who asked.

## 12. Audit and data

**Audit.** Every upload, AI call, calculation, correction, override, review, sign-off, outcome and question writes an
append-only event with who, when, before, after and reason. A case's audit is shown on *HITL actions*.

**Case trail.** For a finding, flag, calculation, waterfall option, timing item or report, a command-line tool shows what
it rests on: document line, calculation, rule or guideline passage, settings version, AI run, and what people did with
the report. It also lists which cases relied on a passage or rule set that has since changed, including reports already
signed off. It holds IDs and codes only, never names, figures or document text, and suggests no outcome. There is no
screen for it. See [case-trail-graph.md](case-trail-graph.md).

**Demo data.** Two stories: Daniel Reyes (purchase, underwriting) and Angela Whitfield (hardship). Synthetic generators
build the documents, including deliberate defects (a pay stub that does not add up, a missing page, an unsourced deposit).
All guideline text and settings are labelled illustrative.

| Stand-in | What it stands in for | How to swap |
|---|---|---|
| Rule-based reader (`PIPELINE_LLM=fake`) | A working model provider | Set `PIPELINE_LLM=auto` and reset the demo |
| Servicing record, investor rules, templates, timing rules | A servicer's own systems and an investor's guide | Replace the settings files |
| Credit report | A bureau connection | A person supplies the document |
| Fannie Mae, Freddie Mac, Regulation X text | The publishers' real text | Replace the files in `data/sources` |

## 13. Acceptance criteria

| # | Criterion | Evidence (under `backend/tests`) | Result |
|---|---|---|---|
| 1 | Every worked example above is reproduced to the cent (income, assets, DTI, credit, budget, rules, lender view) | `golden/test_income_golden.py`, `test_assets_golden.py`, `test_credit_golden.py`, `test_budget_golden.py`, `test_rules_golden.py` | Re-run 9 December: 154 golden tests passed |
| 2 | Every value read from a document keeps the line it came from | `db/test_pipeline.py`, `llm/test_extract.py` | Test exists; not re-run for this document |
| 3 | Every quote in the hardship profile is an exact piece of its cited lines | `llm/test_hardship.py`, `db/test_hardship_api.py` | Test exists; not re-run |
| 4 | The rules do not use duration or intent until a person confirms them | `golden/test_rules_golden.py` (`test_unconfirmed_judgements_need_confirmation_and_are_not_used`) | Re-run: passed |
| 5 | Every figure shows its working | The golden tests above (each result is `{value, working}`) | Re-run: passed |
| 6 | A correction or override needs a reason and the original stays visible | `db/test_review_api.py`, `db/test_recommendation_api.py`, `db/test_income_api.py` | Test exists; not re-run |
| 7 | No screen or report presents a decision | `llm/test_checks.py`, `agents/test_final_wording.py`, `frontend/src/components/copilot/decision-wording.test.tsx` | Test exists; not re-run. Whether the wording is fair still needs a reader |
| 8 | Nothing is sent to the borrower by the system | Design: no send path exists. `db/test_drafts_api.py` covers release as a record | Test exists; not re-run |
| 9 | A borrower sees only their own application and is refused on every staff route | `db/test_endpoint_matrix.py`, `db/test_account_access.py`, `api/test_roles.py` | Test exists; not re-run |
| 10 | A personal loan case never reaches a mortgage screen | `db/test_lending_journey.py` | Test exists; not re-run |
| 11 | Both demo stories run through the HTTP API, upload to sign-off | `db/test_demo_stories.py` | Test exists; not re-run |
| 12 | `Proceed` and `Do not proceed` lock a file; a referred file needs a different person | `db/test_lending_journey.py` (personal loan journey), `db/test_endpoint_matrix.py` (mortgage outcome route). The mortgage case uses the same outcome function | Test exists; not re-run |

The suite had 3,314 tests collected on 9 December (43 live-provider tests are skipped unless `-m live`). Only the
golden tests were re-run for this document; the full suite was not. "Test exists" means a named test covers the
behaviour, not that it was run today. The table records 9 December. On 16 December 2026 the full suite passed (3,601
passed, 9 skipped, live tests not selected); the frontend tests were not run that day.

## 14. Limits and open items

| Item | State |
|---|---|
| Credit report screen | Not built; the analysis and API exist |
| Credit annotations (`PATCH .../credit-analysis/latest/items/{item}`) | Not built |
| Self-employed, retired and other income types | Not built; only the wage earner checklist |
| Mortgage outcome extras (notes on each flagged point, conditions marked met) | Personal loan only |
| A rules-only recommendation so sign-off can precede the agents | Not built; sign-off needs a report |
| Loan records from the SAP replica | Stop at rule-set selection (no investor in the replica) |
| Sending to the borrower | Out of scope by design |
| Public-portal hardening (rate limit, lockout, email check, file scanning) | Not built; synthetic data only |
| Emails or texts to borrowers | Not built; the borrower learns of news only by opening the portal |
| "Hardship resolved" | Only a person can confirm it; a wrong confirmation cannot be undone from the screen |
| Compliance clock | Three sample rules, 2026–2027 holidays; a compliance reviewer must confirm that a request counts as received at the first upload |
| Search by meaning (hybrid retrieval) | Switched on as a demo setting before a person reviewed the reworded question set |
| Agent governance, agent performance, business chat, profile | Menu items marked "soon" |
| Real data | Synthetic only. LangSmith tracing, when on, sends full prompts |
| Scores on live work | Reading documents and the hardship letter, income explanations and guideline answers are not scored |
| Charts and alerts | Set up by hand in LangSmith; not yet confirmed as set up |
| Case trail | Command line only; rebuilt by hand, so it can lag behind the case |

## 15. Delivery phases

| Phase | Content | State |
|---|---|---|
| 1 | Document intelligence, income, completeness | Done |
| 2 | Assets and liabilities, credit analysis | Done |
| 3 | Guideline assistant | Done |
| 4 | Underwriting copilot (agents, conditions, sign-off) | Done |
| 5 | Hardship, budget, rules, lender view, loss mitigation report | Done |
| 6 | Loss mitigation pipeline, second review, compliance clock, communications | Done |
| 7 | Roles and permissions, borrower portal, outcome recording, dashboard, chat | Done |
| 8 | Hardship request in the portal, loan matching | Done |
| 9 | Linked guideline passages and the case trail | Done (10 December) |
| 10 | Scores on live work, charts and alerts, live tests in CI | Built 16 December; charts and alerts to be set up, CI not yet run |

**Suggested next steps (not agreed):** a credit report screen; self-employed income; saved chat history per case;
public-portal hardening; real investor rules and the publishers' guide text; a person's review of the guideline
question set before relying on search by meaning.
