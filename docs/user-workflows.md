# Lending Copilot user workflows

**Read the tags:** **[Built]** works in the code today. Built on 7 December 2026 unless a line says otherwise.
All data is synthetic, every guideline and limit is illustrative, and a person records every outcome.

| Workflow | Started by | Status |
|---|---|---|
| 1. Mortgage onboarding | Borrower | Built |
| 2. Mortgage underwriting | Admin | Built, with outcome recording on the case page |
| 3. Mortgage loss mitigation | Admin | Built, with the borrower hardship request |
| 4. Personal loan onboarding | Borrower | Built |
| 5. Personal loan underwriting | Admin | Built |
| 6. Dashboard and chat | Admin | Built; chat answers need a working model |

**Users.** One staff role, **Admin**, does everything (two demo accounts, so a second person can review).
**Borrowers** create their own login and use the portal at `/apply`.

## 0. What happens to every uploaded document [Built]

```
Upload (PDF, PNG or JPEG)
 → file stored unchanged in S3, recorded against the case
 → pages turned into images; text read from the file, or by OCR
 → table rows also kept with their columns, worked out from where each word sits (only the value reading uses them)
 → a model names the document type
 → a model pulls out the values, each tied to a line on the page
 → code checks the values (for example, totals add up) and flags problems
 → a person confirms or corrects; the original value is kept
```

## 1. Mortgage onboarding [Built]

A borrower's application creates the case. Demo cases staff work on are also loaded into the database.

1. Borrower opens `/apply`, chooses **Mortgage** and creates an account.
2. A draft case (`LP-`) is created. Staff do not see drafts.
3. Borrower fills in: about you, address, employment, income, property, loan amount; and gives consent.
4. Borrower uploads pay stubs, W-2s, tax returns (1040) and bank statements. The "still needed" list updates by itself.
   A wrong file can be replaced; the old one is kept but not used.
5. Borrower submits, once every required document is there and read. A short file (for example less than 30 days of pay
   stubs) is named first and can be sent anyway. The case appears in the admin's queue.
6. The admin adds what the bank supplies: credit report, new housing payment, funds to close.
7. Borrower sees only the status and messages the admin releases:
   `Draft → Submitted → Checking documents → More information needed → With our team → Outcome recorded`.
   A file the admin refers on stays `With our team`.
8. The borrower may **withdraw** after submitting, until an outcome is recorded. One unfinished mortgage application at a time.

First version: salaried borrowers only.

## 2. Mortgage underwriting

### 2.1 What the staff member does

| Step | Action | Screen |
|---|---|---|
| 1 | Borrower names, employment type and reference date are set on the case | No screen yet (demo cases have them) |
| 2 | Upload documents and correct unclear values | Document intelligence |
| 3 | Run the completeness check | Document intelligence |
| 4 | Enter the loan scenario: purpose, occupancy, property value, loan amount, new housing payment, funds to close | Assets and liabilities |
| 5 | Run the income and asset analyses (credit has no screen yet) | Income analysis; Assets and liabilities |
| 6 | Ask for the underwriting report | Underwriting copilot |
| 7 | Accept, edit or reject each suggested condition, add their own, sign off | Underwriting copilot |
| 8 | After sign-off, record `Proceed`, `Do not proceed` or `Refer` | Case page |

A sign-off records that a person reviewed the report. It is not a decision.
`Proceed` or `Do not proceed` locks the file. Reopening it needs a reason and keeps the old outcome.

### 2.2 Documents and where they are used

| Document | Checklist needs | Used by |
|---|---|---|
| Pay stubs | 30 days | Income, assets |
| W-2 | Last 2 tax years | Income |
| Tax return (1040) | Last 2 tax years | Income |
| Bank statements | 2 months | Assets (a model labels each transaction) |
| Credit report | Dated within 120 days | Credit, assets |
| Loan scenario (typed in) | n/a | Assets |

Only the salaried ("wage earner") checklist exists.

### 2.3 What the agents are given

**The agents never open the borrower's documents.** Code gives them a case summary (the "dossier"): stored calculations with
their working, open flags, and unmet checklist items. They can also search this guideline library:

| Source in the library | What it really is |
|---|---|
| Fannie Mae Selling Guide | A paraphrase of selected sections written for the demo, not Fannie Mae's text |
| Freddie Mac Seller/Servicer Guide | Same: a paraphrase of selected sections |
| Sample lender overlay | Invented |
| Sample Investor A guide | Invented (used by loss mitigation rules) |
| Regulation X, 12 CFR 1024.41 | A paraphrase, not the regulation text (mainly loss mitigation) |

### 2.4 Agent flow [Built]

```
"Run report"
  │
CODE        Runs income → credit → assets if missing or out of date
CODE        Builds the dossier and the findings, each with a review priority
  │
SUPERVISOR  Chooses which findings need research and who does it
  ├── Guideline researcher   searches and reads guideline passages
  └── What-if analyst        recalculates ratios with one thing changed
CODE        Finding still without a passage? One follow-up round
CODE        Merges the research
  │
WRITER      Drafts the report
CRITIC      Checks it against the evidence; at most one redraft
CODE        Removes sentences with unknown figures or decision wording
  │
DRAFT REPORT  key figures · findings with evidence · guideline references · conflicts ·
              missing information · risks · suggested conditions · what-if scenarios
```

| Agent | Tools it may use |
|---|---|
| Supervisor | None |
| Guideline researcher | Search passages, read a passage |
| What-if analyst | Recalculate ratios and funds shortfall |
| Writer | None |
| Critic | Look up a stored result, check wording |

If an agent fails, its part shows "not available" and the report still completes.

## 3. Mortgage loss mitigation

### 3.1 What the staff member does [Built]

1. Works on a case that has a loan record (investor, payment, arrears): demo data, or built from the SAP replica.
2. Uploads the hardship documents (**Document intake**).
3. Records dates: request received, application complete, earliest unpaid payment, foreclosure sale, first filing
   (**Pipeline**).
4. Starts the pipeline (**Pipeline**).
5. **Confirms or corrects** the hardship reason, start, expected duration and the borrower's intention (**Hardship and budget**).
6. Reviews the recommendation: may override a rule condition with a reason, add notes, rerun an agent, then sign off
   (**Recommendation**).
7. A **second, different person** also reviews if a condition was overridden or no option that keeps the home is met.
8. Drafts letters, edits, reviews and records their release (**Communications**). **The system sends nothing.**

### 3.2 Documents

| Document | Needed | Used for |
|---|---|---|
| Signed mortgage assistance application | Required | The borrower's stated budget |
| Hardship letter | Required | Reason, start, duration, intention |
| Pay stubs | Required, 30 days | Documented income |
| Bank statements | Required, 2 months | Observed spending |
| Mortgage statement | Optional | Budget |

### 3.3 Pipeline [Built]

```
1 Intake           CODE            loan record → investor → rule set
2 Documents        CODE            completeness checklist
3 Hardship letter  MODEL           reason, start, duration, intention, with quotes
4 Budget           CODE + MODEL    labels transactions; income, expenses, monthly surplus
5 Confirmation     PERSON          the pipeline pauses here
6 Rules            CODE            tests each option in order; lender view
7 Research         AGENTS
8 Report           AGENTS + CODE checks
```

When something changes, only the out-of-date stages run again.

**Options, in order.** The rules stop at the first option whose conditions are all met (Sample Investor A, invented):

| Option | Conditions |
|---|---|
| Repayment plan | Hardship resolved; surplus at least arrears ÷ 6 |
| Forbearance | Hardship temporary |
| Payment deferral | Hardship resolved; surplus 0 or more; 6 months delinquent or fewer |
| Loan modification | Hardship long-term or unknown; wants to keep the home; 35% of gross income is below the current payment |
| Short sale, deed-in-lieu | No earlier option met |

### 3.4 Agent flow [Built]

```
SUPERVISOR plans the research
  ├── Investor guide researcher   guideline library: what each option's rule says
  ├── Regulation X researcher     Regulation X only: what the servicer must do
  └── What-if analyst             reruns the rules with duration, intention, surplus or income changed
WRITER → CRITIC (checks claims about options) → CODE checks → recommendation report
```

| Agent | Tools it may use |
|---|---|
| Investor guide researcher | Search and read passages; read an option's rule result |
| Regulation X researcher | Search and read passages; read case facts |
| What-if analyst | Rerun the rules; read an option's rule result |
| Critic | Look up evidence, check wording, read hardship categories, check option claims |
| Letter drafter (separate) | None: writes only the free sections of a letter |

No words from the hardship letter reach these agents, only categories, months and line references.
Letter types: missing document request, borrower status update, case summary.

**Deadlines tracked:** acknowledge a request within 5 business days; evaluate a complete application within 30 days; no
foreclosure referral before 120 days delinquent. Illustrative, from the paraphrase; not legal advice.

### 3.5 Borrower hardship request [Built]

1. Borrower chooses **Help with my mortgage payments** and gives loan number, date of birth and ZIP.
2. Uploads the four required documents. The request counts as **received at the first upload**.
3. The admin confirms which loan it is. The borrower is never told whether the details matched.
4. The pipeline above starts by itself and pauses for confirmation.
5. The borrower sees missing items and released letters, never the report or loan figures.

A hardship request cannot be withdrawn in the portal.

## 4. Personal loan onboarding (Barbados, BBD) [Built]

1. Borrower opens `/apply`, chooses **Personal loan** and creates an account (a draft `PL-` case).
2. Fills in: date of birth, residency, employer and start date, household size, income by type, housing and living costs,
   debts (including guarantees and buy-now-pay-later), politically-exposed declaration, amount, term, purpose.
3. Gives consent, including the credit bureau check.
4. Uploads national ID or passport, proof of address, job letter, payslips, bank statements.
5. Submits (not possible while a required document is missing; an old or expired one is named first and can be sent
   anyway), then sees status and released messages. `Waiting for your response` means revised terms have been sent,
   with the last day to answer (14 days).
6. May **withdraw** until an outcome is recorded; the status becomes `Withdrawn`. One unfinished personal loan at a time.

## 5. Personal loan underwriting [Built]

### 5.1 Flow

```
BORROWER SUBMITS
AUTOMATIC  fill case → completeness → read values → attach bureau report (synthetic)
           → compare declared with documented → risk grade → rate → instalment
           → affordability and policy checks (including how old each document is) → lane
ADMIN      review documents (correct a value or an answer, with a reason)
           → record employer, sanctions/AML and existing borrowing checks (and proof of other income)
           → consolidation loan: mark the debts it pays off
           → note every mismatch and "for review" result → request anything missing
           → exceptions → revised terms if needed → run the underwriting copilot (one click)
           → decide each condition → sign off the memo → mark accepted conditions met
           → record Proceed / Do not proceed / Refer
```

| Lane | When |
|---|---|
| Information missing | A required document or value is absent, a document is too old (payslip 45 days, address 90, job letter 90, statement 60) or the ID has expired |
| Outside policy | Debt ratio over 45%, money left under BBD 300, or score below 600 |
| Exceptions to review | Debt ratio over 35%, unsecured debt over 6 × take-home, no credit history, short time in job |
| No exceptions found | All checks within limits |

The first lane that applies wins, reading from the top. If the automatic checks fail, the admin sees `Checks failed` and can
retry.

`Proceed` is blocked on prohibited results. Other failed rules need an exception reviewed by a second admin, who can return it
with a reason. `Proceed` also needs every mismatch and "for review" result noted, and every accepted condition marked met.
`Proceed` or `Do not proceed` locks the file; reopening it needs a reason and keeps the old outcome.

### 5.2 Documents and agents

| Document | Used for |
|---|---|
| National ID or passport | Name, date of birth, expiry |
| Proof of address | Address match, date |
| Job letter | Employer, name, start date, date |
| Payslips | Verified gross and take-home income, name, date |
| Bank statements | Take-home pay seen paid in, name, date (outgoing payments are not used) |
| Bureau report (bank supplies) | Score, existing debts, arrears |

As in mortgage, agents do not open documents. They get the dossier (calculations, policy results, flags, recorded
checks) and cite clauses from the credit policy v0.9, the Barbados addendum and the rate sheet, never the mortgage library.
```
"Run the underwriting copilot"
CODE        reruns the checks; builds the dossier and the findings
SUPERVISOR  chooses which findings need research and who does it
  ├── Policy researcher   searches and reads v0.9, the Barbados addendum and the rate sheet
  └── What-if analyst     reruns the calculator and every check with another amount or term
CODE        one follow-up round for gaps; merges the research
WRITER → CRITIC (at most one redraft) → CODE checks
DRAFT MEMO  findings · policy references · other terms tried · suggested conditions
ADMIN       accepts, edits or rejects each condition, adds their own, signs off, marks conditions met,
            records the outcome
```

It never picks terms or says whether the loan should go ahead.

### 5.3 Revised terms (when the loan does not fit as requested)

```
Requested terms (never changed)
 → Admin tries other amounts or terms: instalment, debt ratio, money left, total unsecured,
   total cost and every policy check are recalculated, side by side with the request
 → Admin sends revised terms (only if they pass the mandatory checks)
 → Borrower sees "Waiting for your response", then accepts or does not accept in the portal within 14 days
   (unanswered, the terms expire and the file comes back)
 → If accepted: checks run again, a new credit memo version is drafted
 → Admin records the outcome. Accepting is not the outcome.
```

## 6. Admin dashboard and chat [Built]

- **Dashboard:** one card for Mortgage and one for Personal Banking (cases by status, needing attention, oldest waiting),
  plus recent cases from both. USD and BBD are never added together.
- **Chat:** read-only questions about the portfolio, any case or the personal loan policy. Code fetches and counts; the model
  words the answer; every figure links to its evidence (a case, or a policy rule ID).
