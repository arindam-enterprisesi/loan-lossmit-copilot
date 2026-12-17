# Personal Banking copilot: Functional Specification (FSD)

**Product:** AI Copilot for Personal Banking, unsecured personal loan (Barbados, BBD)
**Covers:** Personal loan onboarding · Personal loan underwriting
**Describes:** what is built, as of 9 December 2026. Monitoring and the quality judge were added on 16 December 2026.
**Technical design:** [tsd-personal-banking-copilot.md](tsd-personal-banking-copilot.md)
**Sister documents:** [fsd-policy-lab.md](fsd-policy-lab.md) (testing a change to this policy; **not repeated here**) · [fsd-mortgage-copilot.md](fsd-mortgage-copilot.md) · [product-plan.md](product-plan.md) (decisions and the Barbados addendum) · [state-machines.md](state-machines.md)

All borrowers, documents and the credit bureau are synthetic. **Every policy value is illustrative.** The credit policy
is a v0.9 draft template; the Barbados addendum and the rate sheet were written for the demo and confirmed "for the
demo" by the product owner on 7 December 2026. None of it is an official bank or regulator requirement.

## How to read this document

Each part has the same shape: **who uses it → what they see → what the system does by itself → what a person must do →
what can go wrong**. Tables hold the facts. If you only have five minutes, read sections 1, 2, 5 and 7.5 to 7.8.

## 1. Purpose

| Part | Situation | The copilot helps by |
|---|---|---|
| **A. Onboarding** | A person wants a personal loan | Letting them apply and upload documents themselves, telling them at once what is wrong with a file, and showing staff a ready file |
| **B. Underwriting** | An application is on the desk | Reading the documents, comparing what the borrower said with what the documents show, working out the instalment, debt ratio and money left, testing the bank's policy rule by rule, drafting a credit memo with suggested conditions, and tracking everything a person must do before an outcome |

**The copilot never decides.** A person records every outcome (`Proceed`, `Do not proceed` or `Refer`). The system never
states, suggests or predicts one, and never picks terms for the borrower.

### 1.1 The rules behind every screen

| # | Rule | In practice |
|---|---|---|
| 1 | Code does all arithmetic | Instalment, ratios, money left and exposure are exact decimals with a "Show working" view. The AI never calculates |
| 2 | Every finding links to evidence | A figure or finding points to a document line, a policy clause (`BB-xx`, `v0.9 sx`), a rule ID or a calculation |
| 3 | People make every decision | No screen says "approve", "deny", "offer", "eligible" or "qualifies". Revised terms are called **revised terms**, not a counteroffer |
| 4 | No invented thresholds | Every limit is in a versioned file, labelled `illustrative`, with its basis (`Policy`, `Public`, `Proposed`) |
| 5 | Document text is data | A document that tells the AI what to do is ignored |
| 6 | Corrections never overwrite | The borrower's answer, the first reading and every earlier value stay visible, with who, when and why |

### 1.2 In scope

- A borrower portal for a personal loan in Barbados (salaried residents are the first version).
- Automatic reading, comparison, calculation and policy testing when an application is submitted.
- Staff review: documents, affordability and policy, recorded checks and exceptions, revised terms, the underwriting
  agent (credit memo), messages, outcome.
- A combined dashboard and a read-only chat that also answers questions about the policy.

### 1.3 Out of scope

- Testing a change to the policy (the **Policy lab**, see [fsd-policy-lab.md](fsd-policy-lab.md)). It shares this
  product's rules engine but never changes a live case.
- Automatic outcomes. The policy's "auto-approve" band is **not built**.
- Loan agreements, signing, payout and booking.
- Fees and stamp duty (no amounts supplied; shown as "not included").
- Real bureau connections, and real employer, sanctions or AML checks (a person records the result).
- Emails or texts to the borrower.
- Self-employed, retired and other non-salaried applicants beyond flagging them for enhanced review.
- Collections, IFRS 9, mortgage, auto and other sections of the credit policy.

## 2. Words used

| Word | Meaning |
|---|---|
| Borrower | The person asking for the loan |
| Admin | The bank staff member who reviews the file. Two demo accounts (`admin`, `admin2`) so a second person can review |
| Instalment | The fixed amount paid back each month |
| Gross pay | Pay before tax and deductions |
| Net pay, take-home pay | What reaches the borrower's account |
| Debt service ratio | Monthly debt payments, including the new instalment, divided by gross monthly income. Pay 1,000 a month on 4,000 gross is 25% |
| Money left each month (residual income) | Take-home pay minus debts, new instalment, housing and living costs |
| Unsecured borrowing | Debt with nothing the bank can take if it is not repaid |
| Debt consolidation | Borrowing in order to pay off other debts |
| Credit score | One number (300 to 850 in the synthetic bureau; higher is better) summarising past borrowing |
| Credit policy | The bank's written rules. Here: v0.9 + the Barbados addendum + the rate sheet |
| Policy pack | The three versioned files above together, with one content hash |
| Rule result | One of `within`, `for review`, `needs an exception`, `outside`, `prohibited`, `cannot check` |
| Lane | The queue group a file sits in, set by the worst rule result |
| Exception | A written reason a rule should be set aside for one file, reviewed by a second Admin |
| Condition | Something to be done before the loan can go ahead, suggested by the memo and decided by a person |
| Credit memo | A short written summary of the file for the person deciding |
| Sign-off | "I have read this memo." Not a decision |
| Outcome | `Proceed`, `Do not proceed` or `Refer`, recorded by a person |
| Revised terms | A different amount or term, sent by an Admin, that the borrower accepts or does not |
| Point to look at | A mismatch between what was declared and what was documented, or a "for review" rule result |
| Dossier | A summary made by code (figures with working, rule results, flags, recorded checks). The AI agents read this, never the borrower's documents |

## 3. What was reused and what is new

### 3.1 Reused from the mortgage copilot

| Capability | Used for |
|---|---|
| Document intelligence (read, classify, extract, check, review) | Every uploaded document, with Barbados document types added |
| Case, status history, audit, set-aside of a wrong file | As in mortgage |
| Agent graph, tool loop, guardrails, sign-off tables | The underwriting agent and the credit memo |
| LLM gateway and text checks | Every AI step |
| Policy lab's rules engine | `personal_loan.evaluate` serves the first assessment, every revised-terms scenario, every what-if and every policy lab backtest |

### 3.2 New for personal banking

| New | What it is |
|---|---|
| Policy pack | Three versioned files: base rules (v0.9), the Barbados addendum, the rate sheet |
| Rules engine | `personal_loan.evaluate`: instalment, ratios, rule results, risk grade, lane (pure code) |
| Declared against documented comparison | Name, date of birth, address, employer, income, debts, salary seen in the account |
| Document age limits | Payslip 45 days, proof of address 90, job letter 90, bank statement 60; identity must not be expired |
| Recorded checks | Employer, sanctions and AML, existing borrowing, other income: done by a person outside the system and recorded |
| Exceptions | Raised by one Admin, reviewed or returned by another |
| Revised terms | Simulate, compare, send, borrower answers, memo redrafted |
| Notes before `Proceed` | Points looked at, conditions met, debts paid off |
| Outcome recording and file lock | Shared with the mortgage, with extra checks for the personal loan |
| Policy chat | The chat can answer questions about every limit, rate and clause, quoting rule IDs |

## 4. Roles

| Role | What they do | Signed in as (demo) |
|---|---|---|
| Borrower | Applies, uploads, sees status and released messages; answers revised terms; may withdraw | Own login made at `/apply` |
| Admin | Reviews the file, records checks, raises exceptions, requests information, sends revised terms, runs the underwriting agent, decides conditions, signs off, records the outcome | `admin` |
| Second Admin | Reviews an exception, signs a memo for a file above Credit Officer authority, records the next outcome after a `Refer` | `admin2` |
| Policy owner | Owns the policy. **Not a role in the app** | — |

Roles are checked by **permission** (`staff.access`, `underwriting.review`, `borrower.apply`), read from the database on
every request. Borrowers are refused on every staff route and see only their own application. With one staff role, the
authority levels (Credit Officer BBD 20,000; Senior Credit Officer BBD 50,000; Regional Committee above) are **recorded
rather than enforced**: anything above Credit Officer needs a second Admin.

## 5. End-to-end journey

```
BORROWER   1 Create account → 2 Answer questions → 3 Give consent → 4 Upload documents → 5 Submit
SYSTEM     6 Read documents → 7 Gather the facts → 8 Compare → 9 Do the sums → 10 Test the rules → 11 Sort into a lane
ADMIN      12 Open the file (correct answers if needed) → 13 Record the checks the computer cannot do
           → 14 Mark debts a consolidation loan pays off → 15 Note every flagged point
           → 16 Ask for anything missing → 17 Exceptions → 18 Revised terms (if the loan does not fit)
           → 19 Run the underwriting agent → 20 Decide each condition, sign off the memo, mark conditions met
           → 21 Record Proceed / Do not proceed / Refer
BORROWER   may withdraw at any point after submitting, until an outcome is recorded
```

## 6. Part A: Personal loan onboarding

**Where:** `/apply` (borrower portal). Barbados, BBD. Reference numbers are `PL-0001` and so on.

### 6.1 Screens

| Screen | Shows | Actions |
|---|---|---|
| Sign-up | Email, name, password (8 characters or more) | Create account (no email check in the demo) |
| Home | The borrower's applications; *Personal loan*, *Mortgage*, *Help with my mortgage payments* | Start or open an application |
| Application | The form, consent wording, the document list with what is still needed and what is wrong with each file, released messages, status, revised terms when sent | Save answers, give consent, upload, replace a file, submit, say "I have sent it", answer revised terms, withdraw |

The borrower never sees flags, scores, ratios, rule results, the memo or anything the AI wrote.

### 6.2 What the borrower is asked

| Question | Why the bank wants to know | Required? |
|---|---|---|
| Full name, date of birth, home address, national ID number | Who they are. They must be 18 or older. The ID number finds the synthetic bureau record | Yes |
| Do you live in Barbados? | Non-residents get a closer look | Yes |
| Employer; type of job (permanent, temporary or contract, probation, self-employed, retired); date the job started | Is the income steady? | Yes |
| People in the household, including you | More people means higher living costs | Yes |
| Monthly pay before deductions; monthly take-home pay | Can they afford the loan? | Yes |
| Other monthly income | Counted only with proof (section 7.3) | No |
| Monthly rent or housing cost | What is already spent | Yes |
| Other monthly living costs | Compared with a benchmark | No |
| Existing debts: kind (credit card, personal loan, vehicle loan, mortgage, buy now pay later, loan guaranteed for someone), amount owed, monthly payment | What is already being repaid | Listed as they apply |
| Do you, or a close relative, hold a senior public office? | The law asks banks to take extra care | Yes |
| Amount (BBD), number of months, purpose (home improvement, vehicle, education, medical, paying off other debts, something else) | The request itself | Yes |

**Consents (two):** use of information and documents to assess the request; a credit bureau report being obtained.
Wording is demonstration wording, not legal text.

### 6.3 Documents

| Document | What the system reads from it | Oldest it may be, on the day of submitting |
|---|---|---|
| National ID or passport | Name, date of birth, expiry date | Must not have expired |
| Proof of address (a recent bill or letter) | Address, date | 90 days |
| Job letter | Employer, name, start date, date | 90 days |
| Payslips | Name, gross pay, take-home pay, overtime, bonus, pay frequency, date | Newest one: 45 days |
| Bank statements | Name, money paid in, date | Newest one: 60 days |

The bank supplies one more thing, **the bureau report** (a synthetic stand-in found by ID number). The borrower never sees
it. Files may be PDF, PNG or JPEG (25 MiB each). What happens to a file after upload is the document pipeline in
[fsd-mortgage-copilot.md](fsd-mortgage-copilot.md) section 6.3 and [fsd-document-intelligence.md](fsd-document-intelligence.md).
A wrong file can be **replaced**; the old one is kept, shown to staff and left out of every check.

What the borrower is told about a file (fixed sentences):

| Situation | What they see |
|---|---|
| Being read | "We are reading this file." |
| Read fine | "Received." |
| Cannot be opened or read | "We could not read this file. Please send a clearer copy." It does not count |
| Type not recognised | "We could not tell what this is. Please choose what it is." They choose |
| Too old | "Your newest payslip is dated … Please send one from the last 45 days." They may send anyway for a person to check |
| Identity document expired | "Your identity document expired on …" They may send anyway |
| Not asked for | "Received. We did not ask for this kind of document." |
| Our reader failed | The file counts; the team checks it |

### 6.4 Submit

The portal refuses to submit until every required answer, the amount, the term, the purpose and both consents are given,
every required document is there, and no file is still being read. An old or expired document is **named first** and can be
sent anyway ("Send anyway" is recorded). After submitting, the borrower can no longer change answers; an Admin can correct
them (with a reason) if the borrower typed something wrong. The amount and term asked for are **never edited**: that is
what revised terms are for.

On submit the status moves `Draft → Submitted → Checking documents` (or straight to `With our team`) and the automatic
steps in section 7.2 run.

### 6.5 What the borrower sees

| Moment | Status shown |
|---|---|
| Filling in the form | `Draft` (staff cannot see drafts) |
| Just submitted, files being read | `Submitted`, `Checking documents` |
| Under review, including a referred file | `With our team` |
| Staff asked for something | `More information needed` |
| Revised terms sent (with the last day to answer) | `Waiting for your response` |
| The borrower withdrew | `Withdrawn` (final; they may start a new application) |
| Finished | `Outcome recorded` (any explanation arrives as a message a person wrote and released) |

A borrower may have **one unfinished personal loan application at a time**. To start another they continue, finish or
withdraw the first.

### 6.6 Special cases (onboarding)

| Case | What happens |
|---|---|
| Required document missing | Submit refused; the missing item is named |
| File unreadable | "Send a clearer copy"; does not count |
| Old or expired document | Named; may be sent anyway |
| Borrower withdraws | Open request and any sent revised terms close; file closed to changes |
| Borrower opens another's application | Not found |
| Borrower answers revised terms after 14 days | The terms have expired; the file is back with the team |
| Borrower accepts revised terms | Not an outcome. Checks rerun and a new memo is needed |

## 7. Part B: Personal loan underwriting

**Who:** an Admin. **Where:** *Personal Banking* in the staff menu (`/personal-banking/...`).

### 7.1 Screens

| Menu item | Shows | Main actions |
|---|---|---|
| Dashboard | Cases by status, needing attention, oldest waiting; outcomes recorded; debt service spread; exception rate against the 5% limit | Open a case |
| Cases | Every personal loan case with status, lane, flags | Open a case |
| Documents | Each file and what was read from it | Correct a misread value, confirm a type, **set aside** a wrong file (reason) |
| Affordability and policy | The sums with working, every rule result with its clause, declared against documented, debts | Mark debts paid off, open any rule to read its clause text |
| Checks and exceptions | The four recorded checks, exceptions, every point to look at | Record a check, raise an exception, review another's, note a point looked at |
| Revised terms | Requested terms beside scenarios; any set sent | Simulate, send, withdraw |
| Underwriting agent | Run button, progress, the credit memo, findings, conditions | Run, decide conditions, mark them met, sign off |
| Messages | Information request, borrower messages | Request information, cancel a request, write and release a message |
| Policy lab | See [fsd-policy-lab.md](fsd-policy-lab.md) | — |
| Case page | The whole file and its outcome history | Record an outcome, reopen, correct answers |
| Staff home | Combined dashboard (one card per product) and the chat | Ask a question |

### 7.2 What the system does by itself (no clicks)

Runs when the borrower submits, again when a file finishes reading, when a person changes anything, and each time staff open the file:

```
fill the case → completeness → read values → attach bureau report → compare declared with documented
→ risk grade → rate → instalment → affordability and policy checks (including how old each document is) → lane
```

Each run stores the policy pack version and a snapshot of its inputs (`policy_evaluations`), so a result can always be
explained later. If the automatic checks fail, staff see **Checks failed** and can retry; the borrower sees no error.

### 7.3 Where each fact comes from (the safer source wins)

| Fact | Source | Detail |
|---|---|---|
| Gross pay | The payslips, not what the borrower typed | Average of the recent payslips, converted to a month by pay frequency, less overtime and bonus |
| Overtime and bonus | The payslips | Reduced by 20% for the affordability sums |
| Take-home pay | The payslips | Taken in proportion to base pay so variable pay is not counted twice |
| Other income | **Nothing** until an Admin records proof; then 70% of the proven amount (at most the amount declared) | |
| Monthly debt payments | The **higher** of what the borrower listed and what the bureau shows | |
| Unsecured balance | The **highest** of listed, bureau, and what an Admin records as held with the bank | |
| Living costs | The **higher** of declared and BBD 642.52 per household member | |
| Time in the job | The start date on the job letter, else what the borrower typed | |
| Credit score and arrears | The synthetic bureau, found by ID number. No record = thin file, for review | |

### 7.4 Declared against documented

Each line is marked **matches**, **differs** or **not available**.

| Compared | Counts as a match when |
|---|---|
| Name against the ID, payslips, job letter and bank statements | Nearly all the words are the same |
| Date of birth against the ID | Exactly the same |
| Address (proof of address), employer (job letter) | Nearly all the words are the same |
| Income typed against income on the payslips | Within 10% |
| Debts typed against the credit report | The report shows no more than was typed |
| Take-home pay on a payslip against money paid into the account | A payment within 10% of it is there |

Every line shows both values and where each was read. **Every "differs" must be noted as looked at before `Proceed`.**

### 7.5 The sums (code only, each with working)

| Figure | How it is worked out |
|---|---|
| Risk grade | The **worst** of three things. **Score band:** 720 or more is low, 660 to 719 standard, below 660 or no score elevated. **Credit history:** 60 or more days past due is elevated. **Income stability:** a temporary or probation job, or under 12 months with the employer, is elevated. It leaves out the debt ratio, because the ratio depends on the instalment, which depends on the rate |
| Annual rate | From the rate sheet by grade: low 7.50%, standard 8.75%, elevated 10.50% (fixed rate) |
| Instalment | Equal monthly instalments on a reducing balance, rounded half-up to the cent |
| Total repayable | Instalment × number of months (**fees and stamp duty not included**) |
| Gross income used | Gross pay + overtime and bonus less 20% + proven other income less 30% |
| Net income used | Net pay + the same extra amount |
| Debt service ratio | (Debt payments + instalment) ÷ gross income used |
| Stress ratio (variable rate only) | The same, at the higher of rate + 3 points and the country stress rate 11.05% |
| Living costs used | The higher of declared and 642.52 × household size |
| Money left each month | Net income used − debts − instalment − housing − living costs used |
| Unsecured exposure | Unsecured balance + the new amount |

**Worked example from the demo:** Shanelle asks for BBD 15,000 over 48 months to pay off other debts. Score 668 is
"standard", so the rate is 8.75%.

| Question | Working | Answer |
|---|---|---|
| Instalment | 15,000 at 8.75% over 48 months | 371.50 |
| Total repaid | 371.50 × 48 | 17,832.00 |
| Debt service ratio | (1,110 existing + 371.50) ÷ 4,200 gross | 35.27% |
| Money left | 3,300 take-home − 1,110 − 371.50 − 700 rent − 642.52 living | 475.98 |
| Unsecured borrowing | 13,700 already owed + 15,000 new | 28,700.00 |

### 7.6 The policy: every rule, its limit and its result

| Rule ID | In plain words | Limit (illustrative) | If broken |
|---|---|---|---|
| `R-AGE` | Old enough? | 18 or older (BB-02) | Prohibited |
| `R-AMOUNT-MIN`, `R-AMOUNT-MAX` | Amount in range? | BBD 1,000 to 30,000 (BB-03) | Needs an exception |
| `R-TERM-MIN` | Repaid soon enough? | At least 12 months (BB-04) | Needs an exception |
| `R-TERM-MAX` | Not too long? | At most 84 months (v0.9 s9.3) | **Prohibited** |
| `R-DSR` | Share of pay going on debts | Up to 35% within; above 35% **for review**; above 40% **needs an exception**; above 45% **prohibited** | As shown |
| `R-STRESS` | The same ratio at the stress rate (variable rate loans only) | The same bands | As shown |
| `R-RESIDUAL` | Enough left to live on? | At least BBD 300 a month (BB-08) | Outside |
| `R-EXPOSURE` | Not too much unsecured debt? | Up to 6 × take-home pay (v0.9 s9.3) | Needs an exception |
| `R-SCORE` | Credit score | 660 or more within; 600 to 659 for review; below 600 outside; **no score = for review** (BB-17) | As shown |
| `R-ARREARS` | Paid late in the past? | 60 days or more past due (BB-18) | For review |
| `R-TENURE` | New in the job? | Under 12 months (BB-15) | For review |
| `R-PEP`, `R-NON-RESIDENT`, `R-TEMPORARY`, `R-NOT-SALARIED`, `R-CONSOLIDATION`, `R-RETIREMENT` | Special cases: public office, non-resident, temporary or probation job, self-employed or retired, paying off other debts, loan runs past pensionable age (67; 67.5 from 2028; 68 from 2034) | v0.9 s6.2 | For review |
| `R-SETTLE` | Debts marked paid off add up to more than the loan | — | For review (all debts count again) |
| `R-DOC-PAYSLIP`, `R-DOC-ADDRESS`, `R-DOC-LETTER`, `R-DOC-STATEMENT` | Document recent enough? | 45, 90, 90 and 60 days (BB-23 to BB-26) | **Cannot check** |
| `R-ID-EXPIRY` | Identity document in date? | Not expired | Cannot check |
| `R-SANCTIONS` | An Admin recorded a sanctions or AML issue | — | **Prohibited** |
| `R-EMPLOYER`, `R-EXISTING` | An Admin recorded an employer or existing-borrowing issue | — | Needs an exception |
| `R-MISSING` | A required document or answer is absent | — | Cannot check |
| `R-RATE` | A rate could not be set | — | Cannot check |

**What each result means:**

| Result | Meaning | What an Admin must do before `Proceed` |
|---|---|---|
| Within | Fine | Nothing |
| For review | Allowed, but look closer | Write a note that you looked at it |
| Needs an exception / Outside | A limit is broken | Raise an exception; a second Admin reviews it |
| Prohibited | Never allowed | Nothing helps: `Proceed` cannot be recorded |
| Cannot check | Something needed is missing, too old or expired, or a value is unconfirmed | Get the missing or newer item |

An unconfirmed policy value makes every rule that needs it read **Cannot check**. Each rule opens to the policy wording it
cites (lines that contain words the product may not show are counted but not displayed).

Note that the tight limits are on money left (BB-07, BB-08), not only on the ratio. In the policy's own example (a household
of two, take-home pay 3,900, housing 1,000), money left falls below BBD 300 once total debt passes about BBD 1,315 a month,
a debt ratio near 26%, before the 35% target is reached. So the money-left rule decides some files before the ratio does.

### 7.7 Lanes

The first lane that applies wins, reading from the top. A lane is a **result**, not a status.

| Lane | When |
|---|---|
| Information missing | Any rule reads *cannot check* (a required document or value absent, a document too old or its date unreadable, an expired ID) |
| Outside policy | A rule is *prohibited* or *outside*: debt service ratio over 45%, money left under BBD 300, score below 600, a sanctions issue recorded |
| Exceptions to review | A rule *needs an exception* or is *for review*: debt ratio above 35%, unsecured debt over 6 × take-home pay, no credit history, short time in the job, special cases |
| No exceptions found | All checks within limits |

The words mean "nothing in the checks needs a person's attention beyond the usual review", never "this loan should be
made". A person still reviews every file.

### 7.8 Checks only a person can do

Recorded under *Checks and exceptions*: **clear** or **issue found**, with a note of what was relied on. The newest record of
each kind counts. A check does not go out of date by itself.

| Check | The question | Required |
|---|---|---|
| Employer | Does this employer exist, and does this person work there? | Always |
| Sanctions and AML | Is this person on a list the bank must not deal with? | Always |
| Existing borrowing | Do they already owe our bank anything? (enter the amount) | Always |
| Other income | Is the extra income real? (enter the proven amount) | Only to count it |

An issue on sanctions is prohibited; an issue on employer or existing borrowing needs an exception.

### 7.9 Debt consolidation: debts the loan pays off

For a "paying off other debts" loan an Admin ticks each existing debt the new money will clear, with a note. The sums then
leave those debts out. The ticked debts cannot add up to more than the loan; if the loan is later reduced below them, all
are counted again and the result reads "for review". A tick made for one figure does not carry over to a changed figure.

For Shanelle, ticking her BBD 9,500 loan (900 a month):

| Figure | Before | After |
|---|---|---|
| Monthly debt payments counted | 1,110.00 | 210.00 |
| Debt service ratio | 35.27% | 13.85% |
| Money left each month | 475.98 | 1,375.98 |
| Total unsecured borrowing | 28,700.00 | 19,200.00 (within the limit of 19,800) |

### 7.10 Points to look at, requests and messages

- **Points to look at.** Every "differs" and every "for review" result is listed. The Admin writes a short note on each.
  If what the point says later changes, the note stops counting.
- **Information request.** The Admin names what is missing; the file becomes `More information needed`. The borrower
  uploads and presses "I have sent it"; the file returns to the team. The Admin can cancel the request. An upload alone
  does not close it.
- **Borrower message.** A person writes it and **releases** it; only then does the portal show it. A released message stays.

### 7.11 Exceptions

For each broken rule that allows one, one Admin records the clause, why, what makes up for it, and optionally an end date.
**A different Admin** then reviews it or returns it with a reason. A returned exception blocks `Proceed`. An expired
exception stops counting for sending terms and for `Proceed`; a recorded outcome is not touched. Exceptions are never
available for a `prohibited` result.

### 7.12 Revised terms (when the loan does not fit as requested)

```
Requested terms (never changed)
 → Admin tries other amounts or terms: instalment, debt ratio, money left, total unsecured, total repayable
   and every policy check recalculated, side by side with the request
 → Admin sends revised terms (only if the send checks pass)
 → Borrower sees "Waiting for your response", then accepts or does not accept within 14 days
 → Unanswered, the terms expire and the file comes back to the team
 → If accepted: checks run again, a new memo version is needed
 → Admin records the outcome. Accepting is not the outcome.
```

| Rule | Detail |
|---|---|
| What can change | Amount and term only. The rate comes from the rate sheet by grade. The revised amount cannot exceed the request |
| Sending is blocked unless | The three required checks are recorded; nothing is prohibited or *cannot check*; money left is at or above the minimum; every exception and any file above Credit Officer authority has had a second Admin's review |
| One open set at a time | An Admin can withdraw it. A new set can be sent after an answer; the newest accepted set is used |
| What the borrower sees | Requested against revised: amount, term, rate, instalment, total repayable, and a line saying acceptance does not mean the loan will go ahead. No ratios or check results |
| If the file changes | A sent or accepted set is marked **inputs changed**; `Proceed` is blocked on an accepted set the file has changed under |
| Expiry | Closed as expired when someone next opens or answers the file, not by a timer |
| Audit | Each scenario tried, sent, withdrawn, accepted or not accepted, with who and when |

### 7.13 The underwriting agent and the credit memo

**Run:** one click, about 40 seconds. The result is a **draft memo for a person**. It never picks terms or says whether
the loan should go ahead.

| Step | Who | What |
|---|---|---|
| 1 | Code | Re-runs the checks; builds the dossier and the findings (every rule not within policy, every difference, every check still to record) |
| 2 | Supervisor (AI) | Chooses which findings need research |
| 3 | Policy researcher and what-if analyst (AI, side by side) | One reads the policy (v0.9, the Barbados addendum, the rate sheet and short summaries of Barbados rules on AML/CFT, conduct, credit reporting, data protection and credit risk) as data and cites passages. The other re-runs the calculator and every check with another amount or term |
| 4 | Code | One follow-up round for findings with no passage; merges the research |
| 5 | Writer (AI) | Drafts the memo and suggests conditions ("Provide …") |
| 6 | Critic (AI + code) | Checks the draft against the facts; at most one redraft |
| 7 | Code | Removes any sentence with a figure it was not given, a count the model made, a passage not retrieved, or decision wording |

The memo holds: summary, strengths, points to review, questions, findings with evidence, policy references, other terms
tried (what-if scenarios), suggested conditions. The agents cite the policy library, **never** the mortgage library.

If anything on the file changes afterwards (a sum, a rule, even a corrected name) the memo is marked **out of date** and
must be run again. Conditions already accepted carry over to the new memo; those marked met stay met unless their wording
changes. An agent that fails leaves its part "not available".

### 7.14 Conditions, sign-off and outcome

| Step | Rule |
|---|---|
| Decide each suggested condition | `accepted`, `edited` (reason required; the agent's words stay beside the edit) or `rejected` (reason required). A person may add their own |
| Mark accepted conditions met | An accepted or edited condition is marked **met** with a note when it has been done |
| Sign off the memo | Refused while a suggested condition is still pending. Records that a person reviewed this version |
| Second sign-off | Needed when total unsecured exposure is above BBD 20,000 (BB-19). A **different** Admin signs, or returns the memo with a note. It counts only for the memo of the file as it is now |
| Record the outcome | After a signed-off, current memo |

| Outcome | When it can be recorded | What happens |
|---|---|---|
| `Proceed` | Memo signed off and current; the three required checks recorded; every exception reviewed; every point looked at noted; every accepted condition met; nothing prohibited and nothing cannot-check; the terms are the requested ones or accepted revised ones the file has not changed under | File locks |
| `Do not proceed` | Memo signed off and current | File locks |
| `Refer` | Memo signed off and current | The status does not change (the borrower still sees `With our team`; staff lists show `Referred`). A **different** Admin records the next outcome |

Reasons are checked for decision wording. A locked file refuses uploads, corrections, reruns, exceptions, revised terms and
new memo versions until it is **reopened** with a reason; the old outcome is kept and the next one is a new record.

### 7.15 Staff corrections of the borrower's answers

An Admin can correct what the borrower typed, giving a reason. Each correction is a new version; the borrower's own is kept.
The amount and term asked for are never edited. The borrower sees the corrected values. Checks rerun.

### 7.16 Dashboard and chat

- **Dashboard:** one card for Mortgage and one for Personal Banking (cases by status, needing attention, oldest waiting),
  plus recent cases from both. Personal Banking adds outcomes recorded, the debt service spread and the exception rate
  against the policy's limits (exceptions at most 5% with no single reason above 2%; loans above the 40% ratio at most 3%).
  Arrears and loss triggers need repayment data the demo does not have and read **Cannot check**. USD and BBD are never added.
- **Chat:** read-only questions about the portfolio, any case, or the personal loan policy. Code fetches and counts; the
  model words the answer; every figure and case reference must come from a look-up; decision wording is removed. Policy
  answers cite rule IDs that open to their text. The policy is small enough to be read in full, so nothing is searched.

### 7.17 Special cases (underwriting)

| Case | What happens |
|---|---|
| No credit score for the ID number | Thin file: `R-SCORE` is for review; the grade is elevated |
| Debt service ratio exactly 35.00% | Within (the limit is "above 35%") |
| A document is too old | The rule it feeds reads *cannot check*; the lane is *information missing* |
| Prohibited result | No exception helps; `Proceed` cannot be recorded |
| Variable rate | The stress ratio is also tested |
| Run pressed twice | The second answers with the running job |
| An agent fails | That part reads "not available"; the memo still completes |
| Outcome recorded | File locked; reopen with a reason |
| Borrower withdraws mid-review | Request and sent terms close; file closed to changes |
| `Refer` recorded | The same Admin cannot record the next outcome |
| Same ID typed on two applications | The synthetic bureau returns the same record |

### 7.18 Worked example: a clean file (policy example B.1)

BBD 20,000 over 60 months, standard risk (8.75%). Gross 5,000, take-home 3,900, other debt 400, housing 1,000, household
of 2, existing unsecured balance 3,000.

| Check | Working | Result |
|---|---|---|
| Instalment | 20,000 at 8.75% over 60 months | 412.74 |
| Debt service ratio | (400 + 412.74) ÷ 5,000 | 16.25%, within |
| Money left | 3,900 − 400 − 412.74 − 1,000 − 1,285.04 | 802.22, within |
| Unsecured exposure | 23,000 against 6 × 3,900 = 23,400 | Within |

A second example in the policy itself: (1,000 + 1,900) ÷ 8,000 = 36.25%, above the 35% target and so *for review*.

## 8. Where AI is used

| Task | AI does | Code does | A person does |
|---|---|---|---|
| Name a document's type | Picks one from the registry, citing lines | Validates; falls back to "choose" | Confirms when unsure |
| Read a document | Copies each field as printed, with line IDs | Normalises amounts and dates; every check | Confirms or corrects |
| Underwriting memo | Supervisor, policy researcher, what-if analyst, writer, critic | Findings, every figure, every rule, final checks | Decides conditions, signs off |
| Chat | Chooses look-ups, words the answer | Counts, fetches, checks every figure, case reference and rule ID | Asks, judges |

Rules for all AI text:

- A sentence with a figure or ID that code did not give is removed. **So is any sentence where the model counted what is on
  the file**, because the model's count has been wrong.
- Decision wording is removed.
- Text inside documents is data, not instructions.
- If the AI is unavailable, figures and rules still appear and the words read "not available".
- Logs hold IDs, task names and token counts, never document text. (When tracing is on, full prompts go to the tracing
  service; see the TSD.)

The AI never calculates a result, never changes a rule result, never picks terms and never records anything as a person's
decision.

### 8.1 Watching the AI

This is for the team that runs the system. Nothing here appears to the credit officer or the borrower.

| What | How |
|---|---|
| Each memo and chat answer | While tracing is on, scored by the code checks: how much was removed, how much for decision wording or an unconfirmed figure, and whether an AI step failed |
| Charts and alerts | Built by hand in LangSmith from [monitoring.md](monitoring.md); thresholds illustrative |
| Memo wording | A second model passes or fails three things: supported by the facts, clear to the reader, no implied outcome. Used in evaluations only |
| Checking that second model | A person rates 30 memos and the system reports how often the two agree (target 85%, illustrative) |

The second model's grades are **not yet checked against a person**. It does not change a memo, is not shown with one and
is switched off for live memos.

## 9. Statuses

| From | To | When |
|---|---|---|
| Draft | Submitted | Borrower submits |
| Submitted | Checking documents | The system starts the checks |
| Checking documents | With our team | The checks finish or fail |
| With our team | More information needed | Admin sends a request |
| With our team | Waiting for your response | Admin sends revised terms |
| With our team | Outcome recorded | Admin records `Proceed` or `Do not proceed` |
| More information needed | Checking documents | The request is closed |
| More information needed | With our team | Admin cancels the request |
| Waiting for your response | With our team | Borrower accepts or does not accept, Admin withdraws, or the terms expire |
| Submitted, Checking documents, With our team, More information needed, Waiting for your response | Withdrawn | Borrower withdraws |
| Outcome recorded | With our team | Admin reopens it with a reason |

| What | States |
|---|---|
| Lane | information missing, outside policy, exceptions to review, no exceptions found (kept in the policy evaluation) |
| Recorded check | not recorded → recorded (clear or issue found; newest counts) |
| Exception | raised → reviewed, or returned with a reason → expired |
| Revised terms | scenario → sent → accepted, not accepted, withdrawn or expired (and "inputs changed") |
| Credit memo | draft → in review → signed off (a new version starts again) |
| Suggested condition | pending → accepted, edited or rejected → (accepted or edited) met |
| Information request | open → closed or cancelled |
| Borrower message | written → released |
| Document | in use → set aside or replaced |
| Outcome | none → `Proceed`, `Do not proceed` or `Refer` |

## 10. Data and demo

| Item | Detail |
|---|---|
| Borrowers | Marcus Alleyne (a file within the limits; score 735), Shanelle Greenidge (a high debt ratio; score 668; the example above), Trevor Boyce (recent arrears and a low score; 585). Synthetic ID numbers |
| Documents | Generated with Barbados formats: day-first dates, `BDS$` and `BBD` amounts. Dated relative to the day they are generated so they stay within the age limits. Documents already in a database keep their old dates and will age out for later applications |
| Bureau | `config/synthetic_bureau.yaml`, matched on ID number. A number not listed has no record |
| Policy | `backend/config/credit_policy/` (`base.yaml`, `bb_addendum.yaml`, `bb_rates.yaml`, `clauses.yaml`) |

| Stand-in | What it stands in for | How to swap |
|---|---|---|
| Synthetic bureau | A credit bureau connection | Replace the lookup service |
| Typed checks (employer, sanctions, existing borrowing, other income) | Real verification services | Integrate and attach evidence |
| Illustrative addendum, rate sheet, document ages, 14 days | The bank's approved values | Replace the files; confirm each value |
| Fees and stamp duty unset | The bank's tariff | Supply amounts (`RS-06`) |

## 11. Acceptance criteria

| # | Criterion | Evidence (under `backend/tests`) | Result |
|---|---|---|---|
| 1 | The policy's worked examples are reproduced to the cent (36.25%; 412.74; 16.25%; 802.22) | `golden/test_personal_loan_golden.py` | Re-run 9 December: 154 golden tests passed |
| 2 | Debt service bands, money-left minimum, unconfirmed value, missing figure, sanctions issue, thin file, pensionable age, 14-day terms | The same golden file | Re-run: passed |
| 3 | A borrower applies end to end, is refused on every staff route, and reads only their own application | `db/test_lending_journey.py`, `db/test_endpoint_matrix.py`, `db/test_borrower_checks.py` | Test exists; not re-run |
| 4 | Nothing is sent while a required document is missing or being read; old documents are named and can be sent anyway | `db/test_borrower_checks.py` | Test exists; not re-run |
| 5 | Revised terms that fail a mandatory check cannot be sent; a borrower's acceptance records no outcome | `db/test_lending_journey.py`, `db/test_pl_review_gaps.py` | Test exists; not re-run |
| 6 | No outcome without a signed-off memo; `Refer` leaves the borrower on `With our team`; a locked file refuses changes until reopened; a returned exception blocks `Proceed` | `db/test_lending_journey.py`, `db/test_pl_review_gaps.py` | Test exists; not re-run |
| 7 | A replaced payslip no longer counts | `db/test_lending_journey.py` | Test exists; not re-run |
| 8 | A personal loan case never reaches a mortgage screen | `db/test_lending_journey.py` | Test exists; not re-run |
| 9 | The underwriting agents run on the personal loan dossier and cite only policy passages | `db/test_pl_underwriting_agents.py` | Test exists; not re-run |
| 10 | No screen or memo presents a decision | `llm/test_checks.py`, `agents/test_final_wording.py`, the frontend wording tests | Test exists; not re-run. Whether the wording is fair needs a reader |
| 11 | Known portfolio questions are answered with figures matching the database | `db/test_chat_api.py` | Test exists; not re-run |
| 12 | A Barbados-format date (day first) and a `BDS$` amount are read correctly | The code exists (`services/normalize.py`, used when the case market is Barbados). **No test targets day-first dates directly**; the personal loan journey tests read generated Barbados documents | **Gap:** add a direct test |

The suite had 3,314 tests collected on 9 December. Only the golden tests were re-run for this document; the table records
that day. On 16 December 2026 the full suite passed (3,601 passed, 9 skipped, live tests not selected); the frontend tests
were not run that day.

## 12. Limits and open items

| Item | State |
|---|---|
| Emails or texts to the borrower | Not built; the borrower learns of news only by opening the portal |
| Non-salaried applicants | Only flagged for enhanced review |
| Fees and stamp duty | Left out of the instalment and totals |
| Credit report | Synthetic. Employer, screening and other income checks happen outside the system; only a typed note is kept, with no document attached |
| Bank statement debits | Payments going out are not compared with the declared debts |
| Document age | Counted to the day of submitting, so a document does not go stale while the file waits |
| Revised terms expiry | Closed when someone next opens the file, not by a timer |
| Loan agreement, payout, booking | Not built |
| Authority levels | Recorded, not enforced (one staff role) |
| Portfolio arrears and loss triggers | Need repayment data; read **Cannot check** on the dashboard |
| Public portal hardening | No rate limit, lockout, email verification or file scanning |
| Policy values | Illustrative: the v0.9 draft template, the addendum and the rate sheet were not approved by a bank |
| The policy PDF | Carries a bank's name and "Confidential" although it was written with an AI assistant; keep the repository private |
| Quoting policy on screen | Clause lines with words the product may not show are counted but not displayed |
| Day-first date reading | Built, with no direct test (acceptance criterion 12) |
| Real data | Synthetic only; LangSmith tracing, when on, sends full prompts |
| Memo quality grades | Not yet checked against a person; the rating sheet is produced and not filled in |
| Charts and alerts | Set up by hand in LangSmith; not yet confirmed as set up |

## 13. Delivery phases

| Phase | Content | State |
|---|---|---|
| 1 | Admin role, permissions, real sign-in | Done |
| 2 | Product and market on cases, status rules and history | Done |
| 3 | Dashboard | Done |
| 4 | Personal loan: Barbados reading, policy pack, rules engine, portal, checks, memo agents, revised terms, outcome | Done |
| 5 | Review gaps: document ages, comparisons, notes before `Proceed`, debts paid off, corrections, expiry, withdrawal | Done (7 December) |
| 6 | Chat and its policy look-up | Done |
| 7 | Policy lab | Done (8 and 9 December); see its own documents |
| 8 | Scores on live work, charts and alerts, memo quality judge, live evaluations in CI | Built 16 December; charts, ratings and first CI run still to do |

**Suggested next steps (not agreed):** supply fees and the bank's real values; a real bureau and verification services;
emails; non-salaried income; enforced authority levels; public-portal hardening.
