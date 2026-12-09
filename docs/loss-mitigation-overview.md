# Mortgage loss mitigation: purpose, workflow and a user story

This describes Pillar 2 of the AI Mortgage Copilot, a demo prototype. All borrower data is synthetic,
and the investor rules and settings are illustrative: they are not any real investor's requirements.
Status is as of 3 December 2026. The functional source of truth is
[feature-design.md](feature-design.md), sections 7 to 9.

> **Amended 7 December 2026:** a borrower can now send a hardship request and documents through the portal and see
> released letters there (nothing is emailed or posted). See [user-workflows.md](user-workflows.md) section 3.5.

## 1. What loss mitigation is

A borrower has a mortgage and has fallen behind on it. If nothing changes, the loan may go to
foreclosure. That is usually costly for the investor who owns the loan, the servicer who manages it
and the borrower who may lose the home.

Loss mitigation is the work of finding out why the borrower fell behind, what they can afford now,
and which alternative to foreclosure the investor's rules allow to be considered.

It mainly protects the investor's and servicer's position, so our report shows the lender's view
first. It can also be how a borrower keeps their home.

### The usual options

| Option | In plain words | Borrower keeps the home? |
|---|---|---|
| Repayment plan | Missed payments are caught up over several months, on top of the regular payment | Yes |
| Forbearance | Payments are paused or reduced for a limited time | Yes |
| Payment deferral | Missed payments are moved to later in the loan | Yes |
| Loan modification | The loan's terms are changed, typically to lower the payment | Yes |
| Short sale | The home is sold for less than is owed, with the investor's agreement | No |
| Deed-in-lieu | The borrower hands the property to the lender instead of going through foreclosure | No |

### Who is involved

| Who | Role |
|---|---|
| Borrower | Sends the application, hardship letter and financial documents. Does not use this system |
| Loss mitigation specialist | The main user: checks the reading, confirms judgements, reviews the report |
| Servicer | Manages the loan and communicates with the borrower |
| Investor | Owns the loan and sets the rules for which options can be considered |
| Compliance reviewer | Owns letter wording and checks regulatory points, including Regulation X (12 CFR Part 1024) |
| Administrator | Maintains the rule set and settings. Makes no case decisions |

## 2. What the copilot is for

The specialist has to read several documents, rebuild the borrower's budget, walk the investor's
rules, think about regulation and write it all up. The copilot prepares that work so the specialist
can check it.

It follows four rules:

1. **Code does all arithmetic.** The AI reads, classifies and writes narrative.
2. **Every finding links to evidence:** a document line, a guideline passage, a calculation or a rule.
3. **People make every decision.** The system shows whether an option's conditions are met. A
   sign-off records that a person reviewed the report; it is not a decision.
4. **No invented thresholds.** Every setting is versioned and labelled illustrative or authoritative.

It does **not** compute final loan terms, send anything to the borrower, or judge whether the
borrower is credible or the servicer complied.

## 3. The workflow

```mermaid
flowchart LR
    A[Documents arrive] --> B[Read and check completeness]
    B --> C[Hardship reading and budget]
    C --> D[Specialist confirms judgements]
    D --> E[Investor rules and lender view]
    E --> F[Agents draft the report]
    F --> G[Specialist reviews and signs off]
    G --> H[Letters and case summary drafted and reviewed]
```

One start of the **pipeline** runs these steps in order, pauses for the specialist's confirmations
and carries on to the report. After a correction, the steps that need no AI recalculate at once and
the report is marked out of date until the pipeline is started again. How the agents work is in
[loss-mitigation-agent-architecture.md](loss-mitigation-agent-architecture.md).

| Step | What happens | Done by |
|---|---|---|
| 1. Documents | Files are classified, read into fields with line references, and compared with a checklist | AI reads; code checks |
| 2. Hardship reading | The letter becomes a profile: reason, onset, duration and intent, each backed by a quote | AI reads; code verifies quotes |
| 3. Budget | Income, expenses and arrears are compared on two bases: as stated and as the documents show | Code (AI labels bank transactions) |
| 4. Confirmation | The specialist confirms or corrects the profile. Corrections need a reason | Person |
| 5. Rules and lender view | Each option's conditions are evaluated in the investor's order; modification is compared with foreclosure | Code only |
| 6. Report | A Supervisor, two researchers, a what-if analyst, a Writer and a Critic research, draft and check the report; code removes unverified figures, unsupported claims and decision wording | AI, then code |
| 7. Review | The specialist can override a condition with a reason, add notes, re-run an agent and sign off. Some cases then need a second, different reviewer | People |
| 8. Communication | Case summary, missing-document request and borrower status update are drafted from templates, checked, reviewed and released as text to copy | Code and AI, then a person |

Alongside these, a person can record the request and its dates, and a **compliance clock** shows
cited, code-computed dates with alerts. Some items hold a release until a person deals with them or
overrides the hold with a reason. The dates and holds are illustrative and are not legal advice.

### The sample rules (Sample Investor A, illustrative)

Options are checked in order. Once one has all its conditions met, later options are not reached.

| Order | Option | Conditions |
|---|---|---|
| 1 | Repayment plan | Hardship resolved, and monthly surplus at least arrears ÷ 6 |
| 2 | Forbearance | Hardship temporary |
| 3 | Payment deferral | Hardship resolved, surplus of zero or more, and 6 or fewer months delinquent |
| 4 | Loan modification | Hardship long-term or unknown, intent to keep the home, and 35% of documented gross monthly income is below the contractual payment |
| 5 and 6 | Short sale, deed-in-lieu | Reached only if no earlier option's conditions are met |

Duration and intent count only after a person has confirmed them. The rules use the **stated**
monthly surplus.

## 4. User story: Angela Whitfield

Angela Whitfield is a synthetic borrower.

### The story

> **As a** loss mitigation specialist,
> **I want** the borrower's documents read, the budget built and the investor's rules applied, with
> evidence for every figure,
> **so that** I can review a hardship case quickly and make my own judgement with confidence.

### The situation

Angela's employer cut their hours from 40 to 30 a week in July 2026. Angela fell behind from August
and by October is 3 payments past due. Angela sends an application, a hardship letter, a mortgage
statement, pay stubs, bank statements and a utility bill, and writes that they want to keep the home.

| Loan fact | Value |
|---|---|
| Unpaid principal balance | 212,400.00 |
| Monthly payment | 1,720.00 |
| Arrears (August to October) | 5,160.00 |

### Step by step

**1. The specialist opens the case.** The documents are classified and read. The completeness check
shows one missing item: the August 2026 bank statement.

**2. The hardship letter is read.** Each item comes with a quote the specialist can trace to its line.

| Item | Reading | Quote |
|---|---|---|
| Reason | Reduction in income | "cut my hours from 40 to 30 a week in July" |
| Onset | July 2026 | "in July" |
| Duration | Unknown | "I do not know whether my hours will return to 40 a week" |
| Intent | Keep the home | "I want to keep my home" |

**3. The budget is built.** Pay per half-month fell from 2,800.00 to 2,100.00, a 25% drop that
matches the cut in hours.

| Measure (monthly unless noted) | Stated | Observed |
|---|---|---|
| Gross income | 4,200.00 | 4,200.00 |
| Net income | 3,350.00 | 3,350.00 |
| "Other" spending | 200.00 | 410.00 (flagged) |
| Total expenses | 3,420.00 | 3,630.00 |
| Deficit | 70.00 | 280.00 |

The housing ratio is 40.95%, up from 30.71% before the cut. Liquid assets of 640.25 cover 12.41% of
the arrears.

**4. The specialist confirms the judgements.** They confirm the reason, the intent to keep the home
and a duration of unknown.

**5. The rules run.**

| Option | Result | Why |
|---|---|---|
| Repayment plan | Not met | Hardship not resolved; surplus of -70.00 is below the 860.00 needed (5,160.00 ÷ 6) |
| Forbearance | Not met | Hardship not confirmed as temporary |
| Payment deferral | Not met | Hardship not resolved and surplus below zero; 3 months delinquent is within the limit |
| Loan modification | **Conditions met** | Duration unknown, intent to keep, and target payment 1,470.00 (35% of 4,200.00) is below 1,720.00 |
| Short sale, deed-in-lieu | Not reached | An earlier option's conditions are met |

**6. The lender view compares modification with foreclosure** (illustrative settings).

| Figure | Working | Amount |
|---|---|---|
| Foreclosure claim | 212,400.00 + 5,160.00 | 217,560.00 |
| Net recovery | 265,000.00 less 15%, less 24,000.00 costs | 201,250.00 |
| Foreclosure loss | 217,560.00 − 201,250.00 | 16,310.00 |
| Payment reduction over 36 months | 250.00 × 36 | 9,000.00 |
| Expected re-default loss | 30% × 16,310.00 | 4,893.00 |
| Modification cost | 9,000.00 + 4,893.00 | 13,893.00 |
| Difference in favour of modification | 16,310.00 − 13,893.00 | 2,417.00 |

**7. The report is drafted.** It covers the lender view, Angela's situation, the options, missing
information, compliance points (including 12 CFR 1024.41(b) on telling the borrower about missing
documents) and items for human review. Final terms read "to be calculated under the investor's own
method".

**8. The specialist reviews and signs off.** They check the evidence, override a condition with a
reason if they disagree, and record their review. Any decision on the loan is made by authorised
people.

**9. Follow-up with the borrower.** The system drafts a request listing the one missing item, the
August bank statement, and a status update saying only that the request is under review and what is
still needed. A person reviews each draft, records its release, copies the text and sends it outside
the system. Had the specialist overridden a condition, the status update would also wait for a
second reviewer.

### Acceptance criteria

| # | Criterion |
|---|---|
| 1 | Every value read from a document links to the line it came from |
| 2 | Every quote in the hardship profile is an exact piece of its cited lines |
| 3 | The rules do not use duration or intent until a person confirms them |
| 4 | Every figure shows its working |
| 5 | Each condition shows its result, the values used and its rule passage |
| 6 | A correction or override needs a reason, and the original stays visible |
| 7 | No screen or report presents a decision |
| 8 | Nothing is sent to the borrower by the system |

## 5. Limits of what is built

| Item | State |
|---|---|
| Loan records from the SAP replica | The replica holds no investor, so such a case stops at rule set selection |
| Loan records, investor rules, templates, timing rules and holds | Simulated or illustrative demo data and settings |
| Wording checks on agent and drafted text | They read the usual wordings; a person still reviews every report and draft |
| Compliance clock | Three sample timing rules and a 2026 to 2027 holiday list; it never says whether anyone complied |
| Sending to the borrower | Out of scope: the system gives text to copy |
| Final modification terms | Out of scope by design |

## 6. Glossary

| Term | Meaning |
|---|---|
| Arrears | Missed payments still owed |
| Delinquent | Behind on payments |
| Hardship | The event that stopped the borrower paying as agreed |
| Waterfall | The investor's fixed order for checking options |
| Lender view | A simplified comparison of an option's cost with the loss from foreclosure |
| Housing ratio | Monthly housing payment divided by gross monthly income |
| Override | A person's change to a rule result, or to a timing hold, recorded with a reason |
| Sign-off | A record that a person reviewed a report. Not a decision |
