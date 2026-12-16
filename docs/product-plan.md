# Lending Copilot product plan

> **Build status, 7 Dec 2026.** Phases 1 to 6 are built; sections below were written as the plan.
> **8 Dec:** the policy lab (phase 7) is built from its own plan; see [policy-lab.md](policy-lab.md).
> **Not built:** `party_contacts` and `users.party_id` (a borrower's
> username is their email); emails or texts to borrowers; public-portal hardening.
> **Added later on 7 Dec:** document age limits, more comparisons, notes before `Proceed`, conditions marked met,
> debts paid off, staff corrections, expiry of revised terms, withdrawal and one open application (see 4.2).
> **Policy text:** each check opens to the v0.9 lines or addendum values it cites. Lines using words that CLAUDE.md
> rule 3 keeps off screens ("approval" and the like) are counted but not shown.
> **Underwriting copilot:** its own page in Personal Banking, built like the mortgage one: code lists the findings, a
> supervisor plans, a policy researcher reads v0.9, the addendum and the rate sheet as data and cites passages, a
> what-if analyst reruns the calculator and checks on other terms, then writer, critic and code checks. The admin
> accepts, edits or rejects each suggested condition, signs off and records the outcome.
> **Tried by hand on the real model (7 Dec):** the memo narrative, the chat and reading the Barbados documents.
> Answers taken on open status questions are in [state-machines.md](state-machines.md).

## Context

The repo today is a US mortgage demo (underwriting and loss mitigation) for internal staff. You want a lending copilot with one
Admin role, borrower self-service onboarding, a new Personal Banking (personal loan) copilot for CIBC Caribbean, one dashboard
across both, a chatbot that knows all cases, and later credit policy optimisation.

## 1. Decisions so far

| Topic | Decided |
|---|---|
| Access | Role-based access; Admin is the only staff role for now |
| Onboarding | Borrower self-service with their own login |
| Personal loan market | CIBC Caribbean, **Barbados** first (BBD) |
| Mortgage | Stays fully US |
| Decisions | A person records every outcome; the system never decides |
| Credit policy | `docs/CIBC_Caribbean_Retail_Credit_Policy_(Copilot).pdf` v0.9 is the **sole regional base**, left unchanged |
| Barbados values | Separate illustrative addendum and rate sheet (Appendices A, B), all confirmed 7 Dec for the demo; fees unset |
| Outcome words | `Proceed`, `Do not proceed`, `Refer`, for mortgage and personal loan underwriting. Loss mitigation unchanged |
| Borrower accounts | Self sign-up with email and password; no email verification in the demo |
| Screens | Built in these sessions, including `frontend/` (tell Amogh, to avoid clashing edits) |
| Debt service ratio | ≤35% within; 35-40% above target; 40-45% needs an exception; >45% prohibited |
| Chatbot v1 | Portfolio questions and questions on any case; read-only |
| Hardship requests | In the portal, first version. Received at first upload; borrower gives loan details, a person confirms the match |
| Credit memo | Drafted on one click; checks and calculations run automatically |
| Build order | Personal loan before the mortgage portal and hardship requests |
| Audience | Demo only, synthetic data; public-portal security hardening is listed but not built |
| LoanStore | Our onboarding is standalone, with no connection to it |
| Wrong files | Replaced or set aside, never deleted; left out of checks |
| Changed loan terms | Admin may send revised amount or term; borrower accepts or not; acceptance is not the outcome (see 4.2a) |
| Sign-in | Real mode is the default; pretend mode (sample data, no login) only when switched on deliberately |
| Role changes | Role and account status are read from the database on each request, so changes apply at once |
| Sign-off | The credit memo or underwriting report is signed off before any outcome is recorded |
| After an outcome | `Proceed` or `Do not proceed` locks the file; reopening needs a reason and keeps the old outcome |
| Refer | The borrower stays on `With our team` (all statuses: see 4.6) |
| Before `Proceed` | Every mismatch and "for review" result noted; every condition decided and accepted ones met |
| Document age | Payslip 45 days, proof of address 90, job letter 90, bank statement 60 (illustrative) |
| Debts paid off | An admin marks which existing debts a consolidation loan pays off |
| Revised terms | Open for 14 days (BB-22) |

## 2. Product shape

```
Admin app (staff)
├── Home: combined dashboard + chatbot
├── Mortgage copilot            US, USD        (exists)
│   ├── Underwriting
│   └── Loss mitigation
└── Personal Banking copilot    Barbados, BBD  (new)
    ├── Personal loan underwriting
    └── Policy lab              (later)

Borrower portal (/apply): apply for a loan or ask for hardship help, upload documents, see status. Nothing else.
```

## 3. Where each request stands

| # | Request | Exists | Missing | Size |
|---|---|---|---|---|
| 1 | Admin + role-based access | 3 roles; Admin refused on 22 write routes | Permission map; Admin can do everything | S |
| 2 | Borrower onboarding | Staff upload, document reading, completeness engine | Borrower login, application, portal. No screen creates a case today | L |
| 3 | Personal loan copilot | Pipeline, analyses, agents, sign-off (all assume US mortgage) | Product concept, Barbados reading, policy rules, outcomes, screens | L |
| 4 | Combined dashboard | A basic dashboard per pillar | Case status, recent activity, case links, combined view | M |
| 5 | Cross-case chatbot | One-off guideline Q&A | Chat history, case lookup tools, screen | M |
| 6 | Policy optimisation | Pure rules engine pattern, config versioning | Nearly everything (own plan later) | L |

## 4. User flows

### 4.1 Borrower

1. Opens `/apply`, picks Mortgage or Personal loan, creates an account (email, password).
2. Starts an application. A case is created at once in **Draft**, hidden from staff queues, dashboard and chat
   (documents cannot exist without a case). Hardship requests differ: see 4.1a.
3. Fills the step form, gives consents (including credit bureau check).
4. Uploads documents. Each is read on upload; the "still needed" list updates automatically, and the page says what is wrong
   with a file (built 8 Dec, code only, no agent).
5. Submits. The case appears in the staff queue. Loan applications cannot be sent while a required document is missing or
   still being read:

| Situation | What the borrower gets |
|---|---|
| File cannot be opened or read | "Please send a clearer copy"; it does not count |
| Type not recognised | Chooses what it is |
| Too old or expired (personal loan, BB-23 to BB-26), or the mortgage checklist only partly met | A warning; may send anyway for a person to check |
| Our reader failed | The file counts; the team checks it |

   Hardship requests are not held back: they count as received at the first upload.
6. Sees status only: `Draft → Submitted → Checking documents → More information needed → With our team → Outcome recorded`,
   plus `Waiting for your response` for revised terms (personal loan), and messages a person has released. See 4.6.
7. May **withdraw** a submitted loan application. One unfinished application of each kind at a time.

The borrower never sees flags, scores, AI text, policy results or bank-supplied documents.

| | Mortgage (US) | Personal loan (Barbados) |
|---|---|---|
| Form | About you, address, employment, income, property, loan amount | See 5.3 |
| Borrower uploads | Pay stubs, W-2, 1040, bank statements | National ID or passport, proof of address, job letter, payslips, bank statements |
| Bank supplies | Credit report, housing payment, funds to close | Bureau report (synthetic stand-in) |
| First version limit | Salaried only (only that checklist exists) | Salaried only |
| Case reference | `LP-0001` | `PL-0001` |

### 4.1a Borrower: hardship request on an existing mortgage (first version)

1. Signs up, picks **Help with my mortgage payments**, gives loan number, date of birth and property ZIP.
2. Describes the hardship, income and expenses, and uploads: signed assistance application, hardship letter, pay stubs
   (30 days), bank statements (2 months). This is the existing checklist.
3. The system matches the loan quietly. The borrower is never told whether the details matched.
4. A person **confirms the match** (or links the loan by hand). Only then is the loan record attached to an `LM-` case.
5. The existing pipeline starts by itself, pauses for the person to confirm the hardship, then runs the rules and report.
6. Missing items and released letters appear in the borrower's portal. No loan figures, options or report are shown.

**A request counts as received at the first upload.** That date is recorded then and starts the compliance clock, and the case
appears in the staff queue at once as `Started, not submitted`, so no deadline runs unseen. This is the one exception to hidden
drafts. A person can correct the date with a reason. Compliance should confirm the rule against Regulation X.

One open hardship case per loan; later uploads join it. "Application complete" stays a date a person records.

**Gap this exposes:** there is no list of existing loans to match against. Loan records are per case and seeded for the demo,
and SAP-built records have no investor. We need a synthetic servicing register.

### 4.2 Personal loan underwriting, step by step

This section needs no banking knowledge. It describes what is **built today**.

**What is underwriting?** Someone asks to borrow money. Before the bank lends it, a person has to look at three things:
*is this really who they say they are*, *can they afford to pay it back*, and *does the loan stay within the bank's own
rules*. That looking is called underwriting. In this product the computer gathers the facts and does the sums, and a
**person** makes the call.

#### Words used here

| Word | What it means |
|---|---|
| Borrower | The person asking for the loan |
| Admin | The bank staff member who reviews the request |
| Instalment | The fixed amount paid back every month |
| Pay before deductions (gross) | Salary before tax and other deductions |
| Take-home pay (net) | What actually reaches the borrower's bank account |
| Debt service ratio | The share of gross pay that goes on loan payments. Pay 1,000 a month with gross pay of 4,000 and it is 25% |
| Money left each month | Take-home pay minus loan payments, rent and living costs |
| Unsecured borrowing | Loans with nothing the bank can take if they are not repaid (no house or car behind them) |
| Debt consolidation | Borrowing in order to pay off other debts |
| Credit report, credit score | A record of past borrowing, and one number that summarises it (300 to 850; higher is better) |
| Credit policy | The bank's written rules about who it lends to and how much |
| Exception | Writing down why a rule should be set aside for this one file. A second admin must review it |
| Condition | Something that has to be done before the loan can go ahead, such as "Provide card statements" |
| Credit memo | A short written summary of the file, for the person deciding |
| Sign-off | "I have read this memo." It is **not** a decision |
| Outcome | The decision a person records: `Proceed`, `Do not proceed` or `Refer` (pass to a colleague) |

#### The whole journey

```
BORROWER   1 Create account → 2 Answer questions → 3 Give consent → 4 Upload documents → 5 Submit
SYSTEM     6 Read documents → 7 Gather the facts → 8 Compare → 9 Do the sums → 10 Test the rules → 11 Sort
ADMIN      12 Open the file → 13 Do the checks → 14 Mark debts paid off → 15 Look at flagged points
           → 16 Ask for anything missing → 17 Exceptions → 18 Revised terms (if needed)
           → 19 Run the copilot → 20 Sign off → 21 Record the outcome
```

The borrower can **withdraw** at any point after submitting, until an outcome is recorded.

#### Part A. The borrower applies (portal at `/apply`)

**1. Create an account.** Email and a password of 8 characters or more. Choosing *Personal loan* creates a file such as
`PL-0002`. While it is a draft, staff cannot see it. A borrower can have only **one unfinished application of each kind**:
to start another, they continue, finish or withdraw the first. (Hardship requests are not limited this way.)

**2. Answer the questions.**

| Asked | Why the bank wants to know |
|---|---|
| Name, date of birth, address, national ID number | Who they are; they must be 18 or older |
| Do you live in Barbados? | Non-residents get a closer look |
| Employer, type of job, start date | Is the income steady? |
| People in the household | More people means higher living costs |
| Monthly pay (before deductions and take-home), other income | Can they afford it? |
| Rent and living costs | What is already spent |
| Existing debts | What is already being repaid |
| Holds a senior public office, or a close relative does? | The law asks banks to take extra care |
| Amount, number of months, what it is for | The request itself |

**3. Give consent** to use the information and to obtain a credit report.

**4. Upload documents** (PDF, PNG or JPEG). A wrong file can be replaced; the old one is kept but ignored.

| Document | What it is | What the system reads from it | How old it may be on the day of submitting |
|---|---|---|---|
| National ID or passport | Proof of identity | Name, date of birth, expiry date | Must not have expired |
| Proof of address | A recent bill or letter | Address, date | 90 days |
| Job letter | The employer confirming the job | Employer, name, start date, date | 90 days |
| Payslips | Salary slips | Name, gross pay, take-home pay, overtime, bonus, date | Newest one 45 days |
| Bank statements | The account history | Name, money paid in, date | Newest one 60 days |

**5. Submit.** The portal refuses until every required answer and both consents are there, with at least one document.
After this the borrower can no longer change their answers (an admin can correct them, step 12).

#### Part B. The system prepares the file (no clicks)

**6. Read the documents.** Text is read from each page, a model names the document type and pulls out the values, and each
value is tied to the line it came from.

**7. Gather the facts**, choosing the safer source:

| Fact | Where it comes from |
|---|---|
| Gross and take-home pay | The payslips (average), not what the borrower typed |
| Overtime and bonus | The payslips; only 80% is counted |
| Other income | **Nothing** until an admin records proof (step 13); then 70% of the proven amount |
| Monthly debt payments | The higher of what they typed and what the credit report shows |
| Unsecured balances | The highest of typed, credit report, and what an admin records as held with the bank |
| Living costs | The higher of what they typed and BBD 642.52 per person |
| Credit score, late payments | A made-up credit report for the demo, found by ID number |

**8. Compare** what the borrower said with what the documents show. Each line is marked *matches*, *differs* or
*not available*.

| Compared | Counts as a match when |
|---|---|
| Name against the ID, the payslips, the job letter and the bank statements | Nearly all the words are the same |
| Date of birth against the ID | Exactly the same |
| Address, employer | Nearly all the words are the same |
| Income typed against income on the payslips | Within 10% |
| Debts typed against the credit report | The report shows no more than was typed |
| Take-home pay on a payslip against money paid into the account | A payment within 10% of it is there |

**9. Do the sums.** Code only, never the AI, and every figure shows how it was worked out. Real example from the demo
applicant Shanelle, who asks for BBD 15,000 over 48 months to pay off other debts:

| Question | Working | Answer |
|---|---|---|
| Which interest rate? | Credit score 668 is "standard risk" | 8.75% a year |
| Monthly instalment? | 15,000 at 8.75% over 48 months | 371.50 |
| Total paid back? | 371.50 × 48 (fees not included) | 17,832.00 |
| Debt service ratio? | (1,110 existing + 371.50) ÷ 4,200 gross | 35.27% |
| Money left each month? | 3,300 take-home − 1,110 − 371.50 − 700 rent − 642.52 living | 475.98 |
| Total unsecured borrowing? | 13,700 already owed + 15,000 new | 28,700.00 |

These first sums still count the debts she wants to pay off. Step 14 fixes that.

**10. Test the rules.** Each rule comes out as one of these:

| Result | Meaning | What the admin must do before `Proceed` |
|---|---|---|
| Within | Fine | Nothing |
| For review | Allowed, but look closer | Write a note that you looked at it (step 15) |
| Needs an exception / Outside | A limit is broken | Write an exception; a second admin reviews it |
| Prohibited | Never allowed | Nothing helps: `Proceed` cannot be recorded |
| Cannot check | Something needed is missing, too old or expired | Get the missing or newer item |

| Rule, in plain words | Limit (all illustrative) | If broken |
|---|---|---|
| Old enough? | 18 or older | Prohibited |
| Amount in range? | BBD 1,000 to 30,000 | Needs an exception |
| Repaid soon enough? | At least 12 months | Needs an exception |
| Not too long? | At most 84 months | Prohibited |
| Share of pay going on debts | Up to 35% fine; 35-40% for review; 40-45% exception; over 45% prohibited | As shown |
| Enough left to live on? | At least BBD 300 a month | Outside |
| Not too much unsecured debt? | Up to 6 × monthly take-home pay | Needs an exception |
| Credit score | 660+ fine; 600-659 for review; below 600 outside; no score for review | As shown |
| Paid late in the past? | 60 days late or more | For review |
| New in the job? | Under 12 months | For review |
| Special cases | Public office, non-resident, temporary or probation job, self-employed, retired, paying off other debts, loan running past age 67 | For review |
| Documents recent? | The ages in step 4; an expired ID | Cannot check |
| Screening, employer or existing borrowing check found a problem | Recorded by an admin | Screening: prohibited. Employer or existing borrowing: exception |

**11. Sort the file** into one queue group. The first that fits wins:
`Information missing` → `Outside policy` → `Exceptions to review` → `No exceptions found`.
Shanelle lands in *Exceptions to review*: too much unsecured borrowing (limit 6 × 3,300 = 19,800), a debt ratio just
over 35%, and a loan to pay off debts.

#### Part C. The admin reviews (Personal Banking menu)

**12. Open the file** (*Cases*). *Documents* shows each file and what was read; a misread value can be corrected and a
wrong file set aside. If the borrower typed something wrong, the admin can **correct their answers**, giving a reason.
The original is always kept, with who changed it, when and why. The amount and number of months asked for are never
edited (that is what revised terms are for). *Affordability and policy* shows the sums and rules. The checks rerun by
themselves whenever something changes.

**13. Do the checks the computer cannot** (*Checks and exceptions*). For each, record *clear* or *issue found* and
what you relied on.

| Check | The question | Needed |
|---|---|---|
| Employer | Does this employer exist, and does this person work there? | Always |
| Sanctions and anti-money-laundering | Is this person on a list of people banks must not deal with? | Always |
| Existing borrowing | Do they already owe our bank anything? (enter the amount) | Always |
| Other income | Is the extra income real? (enter the proven amount) | Only to count it |

**14. Mark the debts the loan pays off** (*Affordability and policy*; only for a debt consolidation loan). The admin ticks each existing debt the new
money will clear, with a note. The sums then leave those debts out. The ticked debts cannot add up to more than the loan.

For Shanelle, ticking her BBD 9,500 loan (900 a month):

| Figure | Before | After |
|---|---|---|
| Monthly debt payments counted | 1,110.00 | 210.00 |
| Debt service ratio | 35.27% | 13.85% |
| Money left each month | 475.98 | 1,375.98 |
| Total unsecured borrowing | 28,700.00 | 19,200.00 (within 19,800) |

**15. Look at every flagged point** (*Checks and exceptions*, also shown on *Underwriting copilot*). Each *differs* from step 8 and each *for review* from step 10 is listed. The admin
writes a short note on each one. If what it says later changes, the note no longer counts.

**16. Ask for anything missing** (*Messages*). The file becomes `More information needed`. The borrower uploads and
presses that they have sent it, and the file comes back.

**17. Exceptions** (*Checks and exceptions*). For each broken rule that allows one: why, what makes up for it, and
optionally until when. **A different admin** then reviews it, or returns it with a reason.

**18. Revised terms**, if the loan does not fit (*Revised terms*; details in 4.2a). Try a smaller amount or another term
and see every sum and rule again side by side. Sending is blocked unless the three required checks are recorded, nothing
is prohibited or cannot be checked, enough money is left each month, and any exception has been reviewed. The borrower
has **14 days** to accept or not; after that the terms expire and the file comes back. **Accepting is not the outcome.**

**19. Run the underwriting copilot** (*Underwriting copilot*, about 40 seconds). A team of AI helpers writes the memo:

| Helper | Job |
|---|---|
| Supervisor | Picks which findings need a closer look |
| Policy researcher | Reads the bank's rules and quotes the relevant parts |
| What-if analyst | Shows how the figures move with another amount or term |
| Writer | Writes the memo and suggests conditions ("Provide ...") |
| Critic | Checks the memo against the facts; code then removes unsupported figures and decision words |

The admin accepts, edits or rejects each suggested condition and can add their own. When a condition has been done,
the admin **marks it met** with a note. If anything on the file changes afterwards (a sum, a rule, or even a corrected
name), the memo is marked out of date and must be run again. Conditions already accepted carry over to the new memo,
and those marked met stay met unless their wording changes.

**20. Sign off the memo.** Every suggested condition must be accepted or rejected first. If total unsecured borrowing is
above BBD 20,000, a **second admin** must sign too, or return it with a note.

**21. Record the outcome**, with reasons.

| Outcome | When it can be recorded | What happens |
|---|---|---|
| `Proceed` | Memo signed off and current; three checks recorded; exceptions reviewed; every flagged point noted; every accepted condition met; nothing prohibited or cannot-check | File locks |
| `Do not proceed` | Memo signed off and current | File locks |
| `Refer` | Memo signed off and current | A different admin records the next outcome |

A locked file can be reopened with a reason; the old outcome is kept. The flow ends here: signing the loan agreement
and paying out the money are not built.

#### What the borrower sees

| Moment | Status shown |
|---|---|
| Filling in the form | `Draft` |
| Just submitted, documents being read | `Submitted`, `Checking documents` |
| Under review, including a referred file | `With our team` |
| The admin asked for something | `More information needed` |
| Revised terms sent (with the last day to answer) | `Waiting for your response` |
| The borrower withdrew | `Withdrawn` (final; they may start a new application) |
| Finished | `Outcome recorded` (the admin sends any explanation as a message) |

The borrower never sees scores, rules, ratios, the memo or anything the AI wrote. Answers an admin corrected show with
their new values.

#### Known gaps (7 Dec)

1. No emails or text messages: the borrower learns of anything new only by opening the portal.
2. Salaried applicants only; anyone else is only flagged for review.
3. Fees and stamp duty are left out of the instalment and totals: no amounts have been supplied.
4. The credit report is made up. Employer, screening and other income checks happen outside the system; only the
   admin's note is kept, with no document attached to it.
5. Payments going out on bank statements are not compared with the declared debts.
6. Document age is counted to the day of submitting, so a document does not go stale while the file waits.
7. Revised terms are closed as expired when someone next opens or answers the file, not by a timer.
8. No loan agreement, payout or booking.
9. No policy lab (testing a rule change on past applications).
10. The portal is not hardened for public use (no rate limit, lockout, email check or file scanning).

Mortgage underwriting keeps its current screens and sign-off, and gains the outcome recording of step 21.

### 4.2a Revised terms (your requirements, 7 Dec)

Called **"Revised terms"** on screens and in memos: CLAUDE.md rule 3 bans "offer", so not "counteroffer".

Your requirements: keep the requested amount and term; simulate other amounts and terms; recalculate instalment, debt ratio,
residual income, unsecured exposure and total borrowing cost; rerun every applicable policy check for each scenario; compare
requested with proposed; admin sends; borrower accepts or rejects in the portal; memo regenerated on the accepted terms; full
audit trail; acceptance is not the final outcome; no bypass of mandatory policy or compliance rules; reuse the deterministic
calculation and rules code.

Design:
- Requested terms are never edited. Every scenario and every set sent is its own record.
- Admin changes amount and term only. The rate comes from the rate sheet by risk grade. *Proposed:* amount not above the request.
- Total borrowing cost = total interest and total repayable; fees and stamp duty show "not included" while unset.
- **Sending is blocked** unless: person-recorded checks are done; nothing is prohibited or `Cannot check`; residual income is
  at or above the minimum; any exception, and any file above Credit Officer authority, has had a second Admin's review.
- One open set at a time; the admin can withdraw it. While it is open the borrower sees `Waiting for your response`.
  Unanswered after 14 days (BB-22) it expires and the file returns to `With our team`.
- The borrower sees requested against revised: amount, term, rate, instalment, total repayable, and a line saying acceptance
  does not mean the loan will go ahead. No ratios or check results.
- Accepted: checks rerun on current data, a new memo version is drafted, the admin records the outcome. `Proceed` can use
  only the requested terms or accepted revised terms. Not accepted: back to the admin.
- If a document or value changes while a set is open or accepted, it is marked "inputs changed" and rechecked.
- Audit: each scenario tried, sent, withdrawn, accepted or not accepted, with who and when.
- **Reuse, honestly:** no personal loan engine exists. `services/calculations.py` (Decimal, value and working) is reused.
  `services/rules_engine.py` is the loss mitigation waterfall, so only its pure-function pattern is. The new evaluator (P4)
  serves both the first assessment and every scenario.

### 4.3 Admin: dashboard

- One card per copilot: cases by status, needing attention, oldest waiting.
- Recent cases across both: reference, borrower, product, status, last activity, open flags. Each row opens the case.
- Personal Banking extras (policy §21 and §5): outcomes recorded, debt service spread, exception rate against the 5% limit.
- USD and BBD are never added together.

### 4.4 Chatbot

Question → agent picks read-only tools (search, count, case summary, documents, fields, flags, calculations, policy results,
report) → code runs queries and arithmetic → model writes → code checks every figure and case reference came from a tool and
removes decision wording → answer links to the case and evidence.

It also answers questions about the **personal loan policy** (added 7 Dec): one look-up returns every limit, rate and
quoted clause, written out by code, and the answer cites rule IDs that open to their text. The policy is small enough to
be read in full, so nothing is searched. Mortgage guidance stays with the Guideline assistant.

Not in v1: actions, mortgage guideline questions, streaming, search inside document text.

### 4.5 Where documents are stored and how a case's documents are fetched

Borrower and staff uploads take the same path; only the route and the permission check differ.

| What | Where |
|---|---|
| The uploaded file, unchanged | S3: `{S3_PREFIX}cases/{case_id}/documents/{document_id}/original` |
| A picture of each page | Same folder, `pages/{n}.png` |
| File name, type, status, fingerprint, S3 key, `case_id` | Postgres `documents` |
| Each line of text and its position on the page | `pages`, `lines` |
| Values read and corrections; who did what | `extraction_runs`, `fields`; `audit_events` |

- **Upload:** checked (PDF, PNG or JPEG, size limit), stored in S3, recorded in `documents`, then the worker reads it.
- **Fetch:** `GET /cases/{case_id}/documents` lists them; `.../{document_id}/extraction` gives the values;
  `.../{document_id}/pages/{n}` gives a 5-minute S3 link to the page picture. The server checks that the caller may see the case
  and that the document belongs to it. Original files are never sent back.
- **Borrower:** a file joins the draft case as it is uploaded, so submitting moves nothing. A file belongs to one case.
- **Needs:** an S3 bucket. There is no local-folder fallback.
- **Wrong files (new, O7):** nothing can remove or replace a file today. We add **set aside**: a borrower replaces a file before
  submitting, or when asked for it again; an Admin sets one aside with a reason. The old file is kept and still viewable by
  staff, but is left out of completeness, checks, calculations, policy results, memo and chat, which then rerun. Results saved
  earlier stay as history. Replacing a file never moves the hardship received date.
- At least nine modules read a case's documents today, so they must share one "documents in use" filter.

### 4.6 Statuses and what moves them

Every status flow, its rules and its open questions are in `docs/state-machines.md`.

## 5. What your credit policy means for the build

It is a v0.9 draft **template**, not an approved policy, so every limit is configured as `illustrative`. We use the personal
loan parts (§3, 6, 7, 8, 9.3, 10, 12, 13, 18, 19, 21). Mortgage, auto, IFRS 9 and collections sections are not used.

### 5.1 Rules code can check

| Rule | Limit | Clause |
|---|---|---|
| Total debt service ratio (confirmed reading of three overlapping statements) | ≤35% within; 35-40% above target; 40-45% exception; >45% prohibited | §8, §9.3, App A |
| Unsecured exposure | ≤ 6 × verified net monthly income | §9.3 |
| Term | ≤ 7 years | §9.3 |
| Variable-rate stress | Contract rate + 3 points, or country stress rate if higher | §8 |
| Variable income | Reduced by at least 20% | §8 |
| Residual income | Positive and above the country minimum | §8 |
| Enhanced review | Politically exposed, non-resident, temporary or probation, debt consolidation, runs past retirement | §6.2 |

Policy worked example, to become the first golden test: (1,000 + 1,900) / 8,000 = **36.25%**.

### 5.2 What the policy does not give

There is no Barbados addendum, and §2 says a product must not launch without one. The policy gives no interest rate,
living-expense benchmark, residual income minimum, country stress rate, retirement age, score cut-off, product amounts or
authority amounts. Appendices A and B supply them as illustrative values. Any value that is unset or later unconfirmed
makes the rules that need it show `Cannot check`.

### 5.3 What the application form must collect because of it

Date of birth, residency, employment type and start date (probation), household size, housing and living costs, income by type,
debts including guarantees and buy-now-pay-later, politically-exposed declaration, amount, term, purpose, fixed or variable.

The policy's "Auto-approve" band is **not** built. All outcomes are recorded by a person.

## 6. Database schema gaps

58 application tables and 30 SAP replica tables exist. `docs/database-schema.md` is out of date.

### 6.1 Core design choice

Add `cases.product` (`mortgage`, `personal_loan`); `cases.pillar` stays the workflow. A personal loan is `personal_loan` +
`underwriting`. It must **fail closed**: case lookups return mortgage only unless the caller asks for personal loan. Otherwise a
personal loan would silently get an `LP-` number, pass the mortgage checklist and run the mortgage underwriting agents.
Checklists, case references and guideline sources also become product-aware.

### 6.2 Existing tables to change

| Table | Problem today | Change |
|---|---|---|
| `users` | 3 roles; login by username; email not unique; no link to a person record | Add `borrower`, email login, `party_id`, `is_active` (checked on each request) |
| `cases` | No product; `status` always `open`; reference must be `LP-`/`LM-` | `product`, `market`, `source`, `last_activity_at`; the status list in 4.6; `PL-` |
| `documents` | No record of who supplied a file; a wrong file cannot be set aside | `uploaded_by`, `supplied_by` (borrower or bank), `set_aside_at`, `set_aside_by`, `set_aside_reason`, `replaced_by` |
| `credit_scores` | Score must be 300-850 | Range depends on the bureau |
| Money tables | Currency defaults to USD and services do not set it | Set BBD from the case |
| `analysis_runs`, `reports`, `config_versions` | Allowed values are mortgage-only | Add personal loan values, including a credit policy kind |
| `loan_scenarios` | Requires a property value | Unchanged; not used for personal loans |

`sign_offs` already accepts Admin. Document types live in code: add national ID, passport, proof of address, job letter.

### 6.3 New tables

| Table | Holds |
|---|---|
| `applications` | Case, borrower login, product, amount, term, purpose, rate type, currency (the status lives on `cases`) |
| `application_versions` | Declared answers (employment, income, debts, expenses); never overwritten, citable as evidence; a staff correction is a new version with its reason |
| `application_consents` | Consent wording accepted, and when |
| `party_contacts` | Email and phone |
| `information_requests` | What the borrower still has to send |
| `borrower_messages` | Messages and reasons written and released by a person |
| `case_status_history` | Every status change: who, when and why |
| `verification_checks` | Employer, sanctions/AML, existing bank exposure: result, who, evidence |
| `policy_evaluations` | Policy pack version, mode (live, shadow, backtest), **snapshot of inputs**, result per rule, lane |
| `policy_exceptions` | Clause, amount, reason, compensating factors, authority, expiry, second reviewer, reviewed or returned and why |
| `application_outcomes` | Outcome, reasons, evaluation and memo version, final amount, term, rate, loan reference, accepted revised terms if any; append-only |
| `loan_term_proposals` | Revised amount, term, rate, instalment, total cost, its evaluation, status, sent by and when, borrower's response; append-only. Scenarios tried are `policy_evaluations` with mode `what_if` |
| `file_notes` | What a person noted before an outcome: point looked at, condition met, debt paid off; add only |
| `chat_conversations`, `chat_messages`, `chat_tool_calls` | History, citations, what was looked up |
| `servicing_accounts` | Synthetic servicer register, linked to `loans`: investor, balance, payment parts, arrears, months delinquent, as-of date |
| `loan_match_requests` | Details the borrower gave, candidate loan, who confirmed the match and when |

Later (policy lab): drafts, backtest runs and results, historical applications, repayment performance (joined on loan reference).

## 7. Access design

- Routes ask for a **permission** (for example `underwriting.sign_off`), not a role. The map lives in `backend/config/auth.yaml`,
  versioned. Admin has all. `underwriter` and `loss_mitigation` stay defined but get no accounts.
- Borrowers use separate `/api/v1/borrower/*` routes and see only their own application. Every staff router gets a staff-only
  guard (two have none at router level), with a test that borrowers are refused on every operation.
- Replace the inline role checks (`intake`, `lm_pipeline`, `lm_recommendation`, `drafts`, `compliance_clock` routers,
  `timing_runs`, `review_conditions.REVIEWER_FOR`) and add the pillar checks three routers lack.
- Seed two Admin accounts, so second review (loss mitigation, and policy exceptions) still needs a different person.
- Real mode by default: `lib/backend-url.ts` and `lib/api.ts` switch to sample data only when `NEXT_PUBLIC_USE_MOCKS=true`
  (today: unless it is `false`); `frontend/.env.example` changes to `false`; the test setup turns sample data on for the tests
  that rely on it.
- `get_current_user` (`api/deps.py`) looks the user up on every request: a missing or switched-off account gets 401, and the
  database role, not the one in the token, decides permissions. Costs one lookup per request. The screen may show the old role
  until the next sign-in. No screen manages users; changes are made in the database.
- Frontend: an unknown role currently gets both pillars (`lib/session.ts`), and `middleware.ts` blocks anything public like `/apply`.

## 8. Features to build

| ID | Feature |
|---|---|
| A1 | Permission map; Admin does everything; two Admin accounts |
| A2 | Real sign-in is the default |
| A3 | Role and account status read from the database on each request (adds `users.is_active`) |
| F1 | Product, market, fail-closed lookups, case status rules and history |
| F2 | A page per case, so dashboard and chat can link to it |
| D1 | Dashboard summary endpoint |
| D2 | Combined home screen; Mortgage and Personal Banking navigation |
| O1 | Borrower account, login, ownership checks |
| O2 | Application form with saved versions and consents |
| O3 | Borrower upload and status page |
| O4 | Checklist chosen and run automatically; borrower wording; borrower-versus-bank items |
| O5 | Outcome recording after sign-off, file lock and reopen, released messages (both products) |
| O6 | Automatic processing on submit: case details, completeness, bureau report, checks and calculations; rerun on changes; retry after a failure |
| O7 | Replace or set aside a wrong file; every reader of case documents skips it |
| H1 | Synthetic servicing register, loan matching and staff confirmation |
| H2 | Hardship request form and uploads in the portal |
| H3 | Received date recorded, pipeline started after the match, released letters shown in the portal |
| M1 | Barbados reading: day-first dates (today `03/04` reads as 4 March), `BDS$`/`BBD` amounts, prompts that no longer say "US mortgage" |
| P1 | Barbados document types, fields and checklist |
| P2 | Instalment, gross and **net** income, debt service, residual income (`Decimal`, with working) |
| P3 | Consistency and verification checks |
| P4 | Policy rules, evaluation, lanes, exceptions (reviewed or returned); the policy's clauses loaded as citable passages, kept out of mortgage searches |
| P5 | Synthetic Barbados borrowers, documents, bureau reports |
| P6 | Underwriting copilot: agents, prompts and conditions |
| P7 | Underwriting screens |
| P8 | Revised terms: scenarios, comparison, send, borrower response, memo regeneration (see 4.2a) |
| C1 | Chat tools and answer checks |
| C2 | Chat history and screen ("Business chat" is already a menu placeholder) |
| L1 | Policy lab: draft a change, backtest, compare, second-person sign-off, revert |

**Reused with changes:** upload and storage, worker pipeline, field review, completeness engine, income and credit analysis,
flags, audit log, LLM gateway, agent graph and tool loop, report and sign-off.

**Mortgage gaps outside this plan:** no settings or case overview endpoint, no credit screen, no income explanations,
tenant isolation not enforced on the dev database.

## 9. The Taktile guide: what we take

| Guide idea | Use | How |
|---|---|---|
| Four layers: context, rules, human review, monitoring | Yes | Shape of the personal loan copilot |
| Completeness check, credit memo | Yes | Existing engine and agent graph |
| Financial spreading | Adapted | Agent reads payslips and statements; **code** computes |
| Application consistency check | Yes | P3 |
| Research co-pilot | Yes | The chatbot |
| Rules for fixed checks, agents for investigation | Yes | Policy engine is plain code |
| Audit trail and performance dashboards | Partly | Audit exists; dashboards grow later |
| Resolving low-risk files automatically | No | A person records every outcome |
| Agents learning from overrides | No | Overrides are stored; a person changes the policy |
| AML, KYB, SAR, transaction monitoring | No | Out of scope (screening is a recorded manual check) |

It is vendor material; I would not quote its accuracy figures to CIBC.

**ABN AMRO pilot** (SME lending, not retail): 14 credit standards turned into decision flows and backtested on about 2,700 past
applications, cutting testing from six months to 24 hours. Your policy asks for the same thing: backtest limits against 24-36
months of loss data. So L1 needs rules as data, stored inputs (`policy_evaluations`, built from day one) and synthetic repayment history.

## 10. Order of work

| Phase | Content |
|---|---|
| 0 | This doc; open questions answered. Nothing built |
| 1 | A1, A2, A3 (fit the current branch; A3 needs its small migration first) |
| 2 | F1, F2 |
| 3 | D1, D2 |
| 4 | **Personal loan:** M1, P1, P5; portal basics O1-O4 and O7 with the personal loan form; P2-P4; then O6, P6, P7, O5, P8 |
| 5 | **Mortgage and hardship:** mortgage form and outcome step on the same portal, then H1-H3 |
| 6 | C1, C2 |
| 7 | L1 (separate plan) |

Each phase with schema or API changes starts with its own small contract PR and migration PR, merged first.

## 11. Rules and documents to amend

- `CLAUDE.md` rule 3 and the constitution: a person may **record** an outcome; the system never states or suggests one.
- `docs/feature-design.md`: "no borrower onboarding", and the administrator making no case decisions.
- `docs/fsd-document-intelligence.md`: borrower portals out of scope; a question on one case never searches another.
- `docs/loss-mitigation-overview.md` ("the borrower does not use this system") and `specs/002` (borrower screens out of scope,
  released letters are not sent).
- Constitution: names two mortgage pillars only. Needs a version bump.

## 12. Risks

- A borrower portal is public-facing. No rate limit, lockout, token revocation or file scanning today. Synthetic data only.
- Label the portal a demo and do not use CIBC branding without permission.
- Someone could try to claim another person's loan. Match on the server, never say whether it matched, require a person to
  confirm, and limit attempts.
- A letter shown in the portal is not a legally valid notice delivery; compliance would need to rule on that.
- The policy PDF carries CIBC's name and "Confidential" although Copilot wrote it. You chose to commit it, so keep the
  repository private.
- Quoting policy clauses on screen will trip the banned-words check ("approval", "eligibility"); quotes need a marked exemption.
- LangSmith tracing sends full prompts when switched on.

## 13. Open questions

None of these blocks planning.

1. Fees and stamp duty amounts, and the exact booking entity, if you can get them.
2. Compliance to confirm that a hardship request counts as received at the first upload.
3. Settled 7 Dec: revised terms stay open 14 days (BB-22).
4. The open status questions in `docs/state-machines.md`.

## Verification (once building)

- `backend/`: `uv run ruff check . && uv run mypy app && uv run pytest`; golden tests stay green. `frontend/`: `npm test`.
- Phase 1: endpoint matrix shows Admin accepted on every staff route; with no setting at all, the app asks for sign-in; a role change or
  switched-off account takes effect on the next request.
- Phase 2: a personal loan case never appears on a mortgage screen or route.
- Phase 4: policy worked examples as golden tests, written first; a Barbados-format date and amount read correctly; a
  borrower applies end to end, is refused on all staff routes, and cannot read another borrower's application; a replaced
  payslip no longer counts in income or completeness. Revised terms that fail a mandatory check cannot be sent, and a
  borrower's acceptance records no outcome. No outcome can be recorded without a signed-off memo; `Refer` leaves the borrower
  on `With our team`; a locked file refuses uploads and corrections until reopened; a returned exception blocks `Proceed`;
  failed checks can be retried.
- Phase 5: a mortgage application runs end to end; a hardship request with wrong loan details reveals nothing and attaches
  no loan record.
- Phase 6: known portfolio questions answered with figures matching the database.

## Appendix A: Barbados personal loan addendum (illustrative, confirmed for demo)

> A separate document from the base policy, also saved as `docs/credit-policy/bb-addendum-draft.md`.
> **None of this is an official CIBC or Barbados regulatory requirement.** Confirmation means "use it in the demo".

**Basis:** `Policy` = stated in v0.9 (itself a draft template). `Public` = from a public Barbados source, not a bank rule.
`Proposed` = my illustrative figure, with no source. `Open` = no value, so the check returns `Cannot check`.

### A.1 Template fields from §24

| Field | Content | Basis |
|---|---|---|
| Entity and regulator | CIBC Caribbean Barbados operations; Central Bank of Barbados. Exact booking entity and accountable executives unset | Policy §2 / Open |
| Applicable law | Financial Institutions Act, Fair Credit Reporting Act, Market Conduct Guideline, Minors Act. Privacy, AML, e-signature and limitation law for Legal | Policy §2 / Public / Open |
| Products and currency | Unsecured personal loan, BBD, fixed rate | Proposed |
| Bureau and notices | Synthetic bureau; consent before any check; reasons written by a person. Named bureau, retention and disputes unset | Policy §13, §18 / Open |
| Collateral | Not applicable (unsecured) | Proposed |
| Conduct, complaints, collections | Unset; collections out of scope | Open |

### A.2 Parameters

**Status:** `Confirmed 7 Dec` = confirmed by you for the demo; still labelled `illustrative`. `Unconfirmed` = inactive.

| ID | Parameter | Value | Basis | Status |
|---|---|---|---|---|
| BB-01 | Applicants in first version | Salaried residents; others go to enhanced review | Proposed; Policy §6.2 | Confirmed 7 Dec |
| BB-02 | Minimum age | 18 | Public (Minors Act) | Confirmed 7 Dec |
| BB-03 | Loan amount | BBD 1,000 to 30,000 | Minimum Proposed; maximum Public (LoanStore, US$15,000 equivalent) | Confirmed 7 Dec |
| BB-04 | Term | 12 to 84 months | Minimum Public (LoanStore); maximum Policy §9.3 | Confirmed 7 Dec |
| BB-05 | Unsecured exposure | Up to 6 × verified net monthly income | Policy §9.3 | Confirmed 7 Dec |
| BB-06 | Total debt service ratio | ≤30% low risk; ≤35% within; 35-40% above target (flagged for review, no exception record); 40-45% exception, senior authority; >45% prohibited | Policy §8, §9.3, App A (reading confirmed by you) | Confirmed 7 Dec |
| BB-07 | Living costs per household member, monthly | **BBD 642.52**; the higher of this and declared costs applies | Public figure (poverty line, 2016-17 prices); using it as a benchmark is Proposed | Confirmed 7 Dec |
| BB-08 | Minimum residual income, monthly | BBD 300 | Proposed | Confirmed 7 Dec |
| BB-09 | Variable income reduction | 20% | Policy §8 | Confirmed 7 Dec |
| BB-10 | Reduction for tourism, seasonal, commission, remittance income | 30% | Proposed (policy says only "larger") | Confirmed 7 Dec |
| BB-11 | Stress add-on, variable rate | +3 percentage points | Policy §8 | Confirmed 7 Dec |
| BB-12 | Country stress rate | 11.05% (highest published prime 8.05% + 3). Not used while rates are fixed | Proposed from Public | Confirmed 7 Dec |
| BB-13 | Pensionable age | 67; 67.5 from 2028; 68 from 2034 | Public (NIS, ISSA) | Confirmed 7 Dec |
| BB-14 | Loan running past pensionable age | Enhanced review, evidence of later income; no hard maximum age | Policy §6.2, §8 | Confirmed 7 Dec |
| BB-15 | Short tenure | Under 12 months with employer is elevated risk | Proposed (probation review is Policy §6.2) | Confirmed 7 Dec |
| BB-16 | Score scale | 300 to 850, synthetic bureau only; no Barbados scale found | Proposed | Confirmed 7 Dec (with BB-17) |
| BB-17 | Score bands | ≥720 low; 660-719 standard; 600-659 elevated; <600 outside policy; no score means thin-file review | Proposed | Confirmed 7 Dec |
| BB-18 | Recent material arrears | 60+ days past due within 24 months, to specialist review | Definition Proposed; treatment Policy App A | Confirmed 7 Dec |
| BB-19 | Credit Officer authority | Total unsecured exposure up to BBD 20,000, no exceptions | Proposed (levels from §12) | Confirmed 7 Dec |
| BB-20 | Senior Credit Officer authority | Up to BBD 50,000, or any exception | Proposed | Confirmed 7 Dec |
| BB-21 | Regional Committee | Above BBD 50,000 | Proposed | Confirmed 7 Dec |
| BB-22 | Revised terms stay open | 14 days | Proposed | Confirmed 7 Dec |
| BB-23 | Newest payslip, oldest age accepted | 45 days before the application is submitted | Proposed | Confirmed 7 Dec |
| BB-24 | Proof of address, oldest age accepted | 90 days | Proposed | Confirmed 7 Dec |
| BB-25 | Job letter, oldest age accepted | 90 days | Proposed | Confirmed 7 Dec |
| BB-26 | Newest bank statement, oldest age accepted | 60 days | Proposed | Confirmed 7 Dec |

With only an Admin role, the authority level is recorded rather than enforced: anything above Credit Officer needs a second Admin.

### A.3 Lanes (the policy's decision bands without automatic outcomes)

| Lane | When |
|---|---|
| Information missing | A required input or confirmed value is absent, a document is older than BB-23 to BB-26 allow or its date cannot be read, or the identity document has expired |
| Outside policy | A prohibited rule is hit (including a debt service ratio over 45%), residual income is below the minimum (§10: failed affordability), or the score is below 600 |
| Exceptions to review | Exception (including exposure over 6 × net income, which §9.3 words as "normally"), debt ratio above target, elevated risk, thin file, alert or enhanced-review case |
| No exceptions found | Everything within |

The first lane that applies wins, reading from the top.

Portfolio triggers (Policy §5) go on the dashboard: exceptions ≤5% with no single reason above 2%, and files above the
40% debt ratio ≤3% of originations. Arrears and loss triggers need repayment data we do not have, so they show `Cannot check`.

## Appendix B: Barbados personal loan rate sheet (illustrative, confirmed for demo)

Reference only, Central Bank of Barbados, September 2026: commercial banks' weighted average on all loans 5.24%, on selected
loans 4.48%, prime lending 4.00% to 8.05%. **None of these is a personal loan rate**, and none was found published.

| ID | Item | Value | Basis | Status |
|---|---|---|---|---|
| RS-01 | Annual rate, low risk | 7.50% | Proposed | Confirmed 7 Dec |
| RS-02 | Annual rate, standard risk | 8.75% | Proposed | Confirmed 7 Dec |
| RS-03 | Annual rate, elevated risk | 10.50% | Proposed | Confirmed 7 Dec |
| RS-04 | Rate type | Fixed | Proposed | Confirmed 7 Dec |
| RS-05 | Method | Equal monthly instalments, reducing balance, rounded half-up to the cent | Proposed | Confirmed 7 Dec |
| RS-06 | Fees and stamp duty | Left out of the instalment until amounts are supplied | Open | Unset |

The risk grade that sets the rate is the worst of score band, credit history and income stability. It leaves out the debt
ratio, because the ratio depends on the instalment, which depends on the rate. Combining them this way is Proposed.

### B.1 Worked example (second golden test)

BBD 20,000 over 60 months, standard risk (8.75%). Gross 5,000, net 3,900, other debt 400, housing 1,000, household of 2,
existing unsecured balance 3,000.

| Check | Working | Result |
|---|---|---|
| Instalment | 20,000 at 8.75% over 60 months | 412.74 |
| Debt service ratio | (400 + 412.74) / 5,000 | 16.25%, low |
| Residual income | 3,900 − 400 − 412.74 − 1,000 − 1,285.04 | 802.22, within |
| Unsecured exposure | 23,000 against 6 × 3,900 = 23,400 | Within |

**Sensitivity:** for this borrower the residual income test fails once total debt passes BBD 1,314.96 a month (a debt ratio
of about 26.3%), still before the 35% target. So BB-07 and BB-08 will decide some files before BB-06 does. The poverty line
may also already include some housing, which would count housing twice. A good first question for the policy lab.

## Appendix C: How parameters are held

- Three separate versioned files in `backend/config`: base rules (from v0.9, with clause numbers), Barbados addendum, rate
  sheet. Together they form one **policy pack** with a content hash. The policy PDF is never edited.
- Every parameter carries: ID, value, unit, basis, source reference, label `illustrative`, status (unconfirmed or confirmed),
  who confirmed it and when, effective-from and effective-to dates.
- Unconfirmed values are ignored by the rules: the check returns `Cannot check` and the file goes to manual review.
- Evaluation is a pure function of pack and inputs. Each result stores the pack version and the input snapshot.
- **Champion** is the pack that sets the lane. A **challenger** runs in shadow and never changes a lane. A **backtest** replays
  stored or historical inputs under another pack.

## Sources

- `docs/CIBC_Caribbean_Retail_Credit_Policy_(Copilot).pdf` and the Taktile guide PDF in `docs/`
- [Central Bank of Barbados interest rates, September 2026](https://www.centralbank.org.bb/news/interest-rates/selected-interest-rates-comparative-treasury-bill-rates-and-bank-rates-september-2026)
- [IDB financial access diagnostic for Barbados](https://publications.iadb.org/publications/english/document/Financial_Access_and_Inclusion_A_Diagnostic_for_Barbados.pdf) (poverty line, via search summary)
- [ISSA Barbados profile](https://www.issa.int/sites/default/files/documents/2026-09/Barbados.pdf) (pensionable age, via search summary)
- [Barbados Minors Act](https://www.cavehill.uwi.edu/lawlibrary/wp-content/uploads/sites/58/UNICEF-Database/Barbados/Minors-Act-1974-18.pdf) (age of majority, via search summary)
- [ABN AMRO release](https://www.abnamro.com/en/news/abn-amro-partners-with-taktile-to-optimise-and-accelerate-credit-policy-changes-with-ai) (page unavailable; figures from search results and FF News)
- [FF News on the pilot](https://ffnews.com/news/abn-amro-slashes-credit-policy-testing-from-six-months-to-24-hours-029043d5)
- [CIBC Caribbean LoanStore](https://www.cibccaribbean.com/loanstore/personal-loans)
