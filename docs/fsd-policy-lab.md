# Policy lab: Functional Specification (FSD)

**Product:** AI Copilot for Personal Banking, unsecured personal loan
**Use case:** AI-powered credit policy optimisation and backtesting
**Describes:** what is built, as of 9 December 2026. Monitoring was added on 16 December 2026.
**Technical design:** [tsd-policy-lab.md](tsd-policy-lab.md) · **One-page summary:** [policy-lab.md](policy-lab.md)

All policy values are illustrative demo values. All applications and repayment results in the demo are synthetic.

## 1. Purpose

A credit policy person can:

1. see how today's personal loan policy performs on past applications;
2. change some values in a copy of the policy and see what would have been different;
3. get suggested changes that code has already tested;
4. send a change to a second person, with an impact report;
5. export a change that was accepted, so that a person can apply it.

**The lab never changes the policy in force.**

### 1.1 In scope

Unsecured personal loan policy values, backtests on past applications, suggestions, reading a policy PDF, a question
and answer copilot, second-person review, export.

### 1.2 Out of scope

- Changing live underwriting, open cases or past results.
- Any outcome on a person's application.
- New kinds of rule, or changing how severe a rule is. Only values can be tested.
- Interest rate and fee setting.
- Mortgage and other products.
- Shadow runs, staged release and one-click revert.

## 2. Words used

| Word | Meaning |
|---|---|
| Champion | The policy in force today |
| Challenger | A copy of the champion with some values changed |
| Backtest | Running champion and challengers over past applications and comparing the results |
| Within limits | Result is `No exceptions found` or `For review` |
| Newly within limits | Not within limits under the champion, within limits under the challenger |
| Guard | A portfolio test a challenger should pass |
| Lending book | Applications within limits under a policy, plus past loans that were made outside today's limits |
| Booked terms | The amount and term a loan was actually made on, which can differ from the request |
| Earlier / later period | The data before the last 12 months, and the last 12 months |
| Lab limits | The lowest and highest value a challenger may try. Not policy limits |
| Observed bad rate | Share of past loans in the book that went 90 or more days past due within 12 months |
| Estimated bad rate | The same, with an estimate filled in for applications that never had a loan |
| Proposed change | A saved challenger that can be tested, reported and sent for review |

## 3. What was reused and what is new

### 3.1 Reused

| Existing capability | Used in the lab for |
|---|---|
| Personal loan rules engine | Every result in every backtest. There is no second rules engine |
| Policy configuration with sources and versions | The champion |
| Policy clause texts | Showing the wording behind each rule |
| PDF text reading with line numbers | Reading an uploaded policy document |
| AI model gateway and text checks | All AI steps |
| Staff chat | The copilot |
| Background worker, audit log, sign-in, tenant separation | As in the rest of the app |

### 3.2 Gaps that were filled

| Before | Now |
|---|---|
| No way to test a policy change | Challengers and backtests |
| No past applications or repayment history | CSV import and a synthetic data generator |
| No view of why applications stop | Analysis tab |
| No suggestions | Tested candidates, with AI explanation |
| No record of policy versions | Version history |
| No review route for a policy change | Report, submit, second-person review, export |
| `Policy lab` menu item said "Not built yet" | Seven tabs and a copilot |

## 4. Roles

| Role in the journey | What they do | Signed in as (demo) |
|---|---|---|
| Author | Explores data, builds challengers, writes the report, submits | `admin` |
| Reviewer | A different person. Accepts the change, does not accept it, or returns it | `admin2` |
| Policy owner | Applies an exported change outside the app; deals with items the lab cannot change | Not a role in the app |

The lab has its own permissions (view, edit, review). Only the administrator role holds them. The reviewer may not be
the author or the submitter.

## 5. End-to-end journey

```
Open Policy lab
  → choose or create data ............ Data tab
  → see why applications stop ........ Analysis tab (→ "Ask for suggestions": searched on earlier months, checked on later)
  → build a challenger ............... Challengers tab
        (by hand, from a suggestion, from the copilot; a policy PDF makes a proposed change directly)
  → run a backtest ................... Backtests tab (→ open any application)
  → make a proposed change + report .. Reviews tab
  → submit ........................... author
  → review ........................... second person: Accept change / Do not accept / Return for revision
  → export ........................... accepted changes only
  → apply the files and restart ...... a person, outside the app
```

## 6. Screens

**Where:** Personal Banking → Policy lab. At the top of every tab: the **Data** selector, a `Synthetic data` label
when it applies, and **Ask the copilot**.

### 6.1 Policy

| Shows | Actions |
|---|---|
| Rules in force: ID, value, meaning, source, class, rule | Open a rule to read its clause text |
| Controls a change can never switch off | — |
| Consistency notes, for example values that no check reads | — |
| Version history: every policy version the lab has seen and what changed | — |

### 6.2 Documents

| Shows | Actions |
|---|---|
| Uploaded files and their state: `Reading…`, `Read`, `Could not be read` | Upload a PDF |
| Each rule read: quote, line numbers, document value against today's value, condition, exception | `Confirm`, `Correct` (value and reason), `Reject` (reason) |
| Policy values not found in the document; the source lines | `Make a proposed change from confirmed differences` |

Marks on a rule:

| Mark | Meaning |
|---|---|
| Matches today | Same value as the champion |
| Differs from today | Different value |
| Conflicting values | The document gives two values for one limit |
| Unclear | Quote not found, value not in the quote, no value, or the AI was not sure |
| Not an executable rule | No policy value matches it; for the policy owner |
| Stated in more than one place | Same limit and value appears again |
| Mandatory: cannot be changed here | Left out of any proposed change and listed |

Limits: PDF with a text layer only (no scans), 10 MB, 40 pages. The same file is not read twice.

### 6.3 Data

| Shows | Actions |
|---|---|
| Datasets: source, applications, rows left out, state | `Create synthetic data`, `Download CSV template`, import a CSV, `Use` |
| Data quality: period, loans, loans with 12 months of history, loans that went bad, what people recorded, rows with problems | — |

### 6.4 Analysis

| Shows | Actions |
|---|---|
| Within limits today, observed bad rate, requested amounts within limits | — |
| Number of applications in each result group | — |
| **Where applications stop:** numbered findings (`F-01` …) | — |
| Portfolio guards today | — |
| **Suggested changes:** candidates (`C-01` …) with values, effect, guards, whether each holds on the later period, and the AI's reason for the ones it picked | `Ask for suggestions`, `Use as challenger` |
| How many past loans were booked on other terms than asked | — |

Findings cover: the most common reasons, applications stopped by one reason only, near misses, reasons that occur
together, what people recorded against the policy result, loans made outside limits, and applications that would fit
with a longer term.

### 6.5 Challengers

| Shows | Actions |
|---|---|
| Up to five challengers, each a list of "today → new value" | `New challenger`, `Add a value`, `Remove`, `Delete challenger` |
| Hints: unit, regional policy, also changes interest rates, applies only to variable rates, lab limits | `Run backtest`, `Save as proposed change` |

Only changeable values appear in the list. Ratios are typed as decimals (42% is `0.42`). **Challengers that are not
saved are lost when the page is refreshed.**

### 6.6 Backtests

| Shows | Actions |
|---|---|
| Today against each challenger, side by side | Choose an earlier backtest |
| For each challenger: changed values, guards, earlier against later period, rules that keep files out, movement between groups, within limits by segment | `Make a proposed change with its report` |
| Applications behind the figures (first 50) | Filter: all that changed, newly within, no longer within, all |
| One application: mandatory checks, what a person recorded, repayment history, booked terms where they differ, both results, figures and working | Click a reference |

A backtest made against an earlier champion, or before the way figures are worked out changed, shows **Out of date**.

### 6.7 Reviews

| Shows | Actions (depend on the state) |
|---|---|
| All proposed changes: number (`CP-0001`), title, state, author, reviewer | Open one |
| Values, reason, reviewer's note, history | Draft: `Test and write the report`, `Submit for review` |
| Impact report (versioned) | Submitted: `Accept change`, `Do not accept`, `Return for revision` (note needed) |
| Guards that stop acceptance, guards to acknowledge, `Needs more evidence` | Tick each guard to acknowledge before `Accept change` |
| | Returned or not accepted: `Make a revision` |
| | Accepted: `Export the change` · Any report: `Print` |

### 6.8 Copilot

A side panel for questions about the selected data and backtest, for example:

- Which rules stop the most applications?
- What if the debt service ratio line were 42%?
- Which applications missed only by the exposure limit?
- Compare the proposed policy with today's.
- Why is application SYN-00012 outside policy?

It can look things up and test values. It cannot create or change anything. When it has tested values, the answer has
an **Open as challenger** button. The chat is not saved.

## 7. Business rules

### 7.1 Result groups

Each application gets one group, taking the first that applies:

| Order | Group | When |
|---|---|---|
| 1 | Cannot check | A mandatory check is not recorded, or a rule has no information to work with |
| 2 | Outside policy | A mandatory check found an issue, or a rule is prohibited or outside |
| 3 | Needs an exception | A rule needs an exception |
| 4 | For review | A rule asks for a person to look |
| 5 | No exceptions found | None of the above |

### 7.2 Controls no change can switch off

Identity, fraud and sanctions/AML checks; employer and existing borrowing checks; identity document in date; missing
information; enhanced review triggers. An application with a failed or unrecorded check stays where it is under every
challenger.

### 7.3 What can be changed

| Class | Values today | May a challenger change it? |
|---|---|---|
| **Mandatory** | Minimum age 18; debt service ratio ceiling 45%; pensionable age 67 and later steps; payslip, address, job letter and statement age limits | No. The server refuses |
| **Exception-based** | Debt service ratio exception line 40%*; unsecured debt limit 6 times take-home pay*; amount BBD 1,000 to 30,000; shortest term 12 months | Yes |
| **Configurable** | Longest term 84 months*; variable income reduction 20%*; other income reduction 30%; lowest score band 600; debt service ratio target 35%*; officer exposure limit BBD 20,000 | Yes |
| **By a person only** | Money left minimum BBD 300; living cost per household member BBD 642.52; score bands 660 and 720; short tenure 12 months; arrears 60 days | A person may. The suggestion search may only make them stricter |
| **Conditional** | Rate stress add-on 3%*; country stress rate 11.05% | Yes. Applies only to variable rates |
| **Not changed here** | Interest rates and fees; portfolio limits (used as guards); validity days for revised terms; values no check reads | No |

\* Regional policy (v0.9). The lab flags that changing it needs a change to the regional policy, not only the Barbados
addendum.

Values must also stay in order: target ≤ exception line ≤ ceiling; score bands in order; minimums below maximums;
the other income reduction not below the variable income reduction.

**Lab limits** (illustrative, for experiments only): a challenger outside them is refused. For example the debt service
ratio exception line 30% to 45%, the unsecured multiple 3 to 8, the longest term 12 to 120 months, the largest amount
BBD 10,000 to 50,000. The full list is in `backend/config/policy_lab.yaml`.

### 7.4 Guards

| Guard | Passes when | If not passed |
|---|---|---|
| Loans made outside limits | At most 5% of the lending book | **Stops acceptance** |
| One reason for loans outside limits | At most 2% | **Stops acceptance** |
| Above today's debt service ratio line | At most 3% above **today's** 40% line. Moving the line cannot hide these loans | **Stops acceptance** |
| Money left minimum | Neither the minimum nor the living cost figure is lowered | Reviewer must say why |
| Estimated bad rate | Not above today's | Reviewer must say why |

Each guard reads `Within the guard`, `Guard broken`, `Not enough evidence` or `Already over the limit, not made worse`.
The last one applies when today's policy already misses a limit and the change does not make it worse; it does not stop
acceptance.

- A change that does not meet one of the three written limits (v0.9 §5) **cannot be accepted or exported**. It can be
  submitted, so that a reviewer sees it and returns it or does not accept it.
- For the other two, the reviewer ticks each and gives the reason in the note. Both are recorded.
- When the estimated bad rate differs from today's by less than chance would explain, the guard adds
  `Too close to tell on this data`, and the proposal reads `Needs more evidence`.

### 7.5 Repayment evidence

- A loan counts when it has 12 months of history. Bad means 90 or more days past due in that time.
- An application that never had a loan has no outcome. It is given the rate of similar past loans (same reasons under
  today's policy and same score band; otherwise same reasons). With fewer than 25 similar loans it has no estimate.
- Estimates are fixed from today's policy, so a challenger cannot make a borrower look safer.
- **A repayment result is evidence about the terms the loan was made on.** Where a loan was booked on another amount or
  term than asked, "made outside limits" is judged on the booked terms, and the request is estimated from similar loans.
- The estimated bad rate is shown only when at least 80% of the added applications have an estimate. Otherwise it reads
  `Not enough evidence`.
- Estimates describe the portfolio. They are never about one person.

### 7.6 Figures shown

Within limits, each result group, requested amounts within limits, total unsecured borrowing after the loans, middle
(median) debt service ratio and money left, files needing a second person, observed and estimated bad rate, newly and
no longer within limits, files priced differently, counts by rule, and within limits by age, employment, residency,
household size and income. Requested amounts are not a forecast of lending.

### 7.7 Earlier and later period

The last 12 months of a dataset are held back. Suggestions are searched on the earlier applications and then checked on
the later ones. Backtests and reports show both side by side and name any guard that passes in one and not the other.
Data covering a year or less cannot be split.

On the synthetic data this shows the method and how much results move by chance. It does not show that a real result
would last, because the synthetic formula does not change over time.

## 8. Where AI is used

| Task | AI does | Code does | A person does |
|---|---|---|---|
| Read a policy PDF | Finds statements and quotes them | Checks each quote and value; compares with today | Confirms, corrects or rejects each |
| Suggest changes | Picks up to three tested candidates and explains | Makes and tests every candidate | Decides whether to use one |
| Impact report | Writes summary, benefits, risks; a second AI call reviews it | Writes every table; removes unchecked sentences | Reads and reviews |
| Copilot | Chooses look-ups and words the answer | Computes every figure; removes unchecked sentences | Asks and judges |

Rules for all AI text:

- A sentence with a figure or ID that code did not give is removed.
- Decision wording is removed.
- Text inside documents, files and reviewer notes is treated as data, not as instructions.
- If the AI is unavailable, the figures still appear and the words read "not available".
- Questions about imported (not synthetic) applications are not sent to the tracing service.
- While tracing is on, each suggestion, report summary, document reading and copilot answer is scored by the code checks
  (what was removed, and whether an AI step failed), for the team that runs the system. Questions that are not traced are
  not scored. See [monitoring.md](monitoring.md).

Scored results with the real model: [policy-lab-ai-evaluation.md](policy-lab-ai-evaluation.md).

The AI never calculates a result, never sets a policy value and never changes anything.

## 9. Review of a change

```
Draft → Submitted → Change accepted
                  → Not accepted
                  → Returned for revision      (a revision is a new draft linked to the old one)
```

| Step | Conditions |
|---|---|
| Report | Needs a backtest of exactly these values against today's policy |
| Submit | Needs a current report |
| Review | A person other than the author and submitter; a written note |
| Accept | Report still matches today's policy; the three written limits are met; each other failed guard is acknowledged |
| Export | Accepted changes only, and only while the policy has not changed since |

Accepting records that a person reviewed the change. It does not change the policy.

**Impact report contents:** summary, benefits and risks (AI); figures side by side; counts by rule; guards;
limitations. Each version is kept. The browser's print gives a paper or PDF copy.

**Export contents:** the policy configuration files with only the changed value, source and version lines replaced, a
before and after view, and notes for the person applying it.

## 10. Data requirements

One CSV layout serves both synthetic and real data.

| Group | Contents |
|---|---|
| Identification | Anonymised reference, application date |
| Application | Amount, term, purpose, date of birth, residency, employment, household, income, costs, debts, balances, credit score, arrears, rate type |
| Checks | Identity, fraud, sanctions, employer, existing borrowing |
| What happened | Outcome a person recorded, whether a loan was made, amount and term |
| Repayment | Months on book, worst days past due in 12 months, loss amount |

- **Refused:** names, ID numbers, addresses, emails, phone and account numbers, and any column not in the template.
- **Left out and listed:** missing required value, impossible number or date, take-home pay above gross pay, repayment
  without a loan, repeated reference.
- **Warned:** no credit score, no housing cost.
- More than 5% of rows left out blocks testing. Largest file: 20,000 rows, 6 MB.
- Real data should hold at least 24 to 36 months of loss history before a limit is changed (v0.9).

**Synthetic set:** 8,000 applications from December 2022 to November 2025, with the same result each time. It
includes clear files, files just either side of the limits, requests above the largest amount and longest term, thin
files, arrears, failed and missing checks, loans made outside limits, loans booked on a smaller amount than asked, and
a few broken rows.

## 11. Special cases

| Case | What happens |
|---|---|
| Challenger changes nothing | No application moves; it cannot be reported |
| A mandatory value is entered | Refused with the reason |
| Policy changes after a backtest or submission | Marked out of date; cannot be accepted or exported |
| Small repayment sample | `Not enough evidence`; the guard does not pass |
| Dataset with too many bad rows | Saved with its quality report; cannot be tested |
| Same PDF uploaded again | The first reading is shown |
| Scanned PDF | Refused: no text can be read |
| Two confirmed rules give different values for one limit | No proposed change is made; reject one first |
| Background work not available | The request reports that the queue is unavailable |
| AI not available | Figures and candidates appear; words read "not available" |
| Author tries to review their own change | Refused |
| A change breaks a written portfolio limit | Accept and export are refused |
| A value outside the lab limits | Refused with the range |
| A loan was booked on other terms than asked | Judged on the booked terms; shown in the application detail |
| A value was not accepted before | The same candidate is marked `Not accepted before` |

## 12. Acceptance criteria

| # | Criterion | How checked | Result |
|---|---|---|---|
| 1 | A challenger with no changes moves no application | Automated test | Met |
| 2 | Moving the 40% line to 42% changes only ratios between the two | Automated test | Met |
| 3 | A locked value is refused; failed or missing checks never move | Automated test | Met |
| 4 | No lab action changes the live policy, cases or past results | Automated test | Met |
| 5 | No submit without a current report; no review of your own change | Automated test | Met |
| 6 | AI text has no uncomputed figure or decision wording | Automated test with a scripted AI | Met for the code checks. Whether the wording is fair still needs a reader |
| 7 | A CSV with personal data is refused; bad rows are listed | Automated test | Met |
| 8 | Small samples read `Not enough evidence`; synthetic data is labelled | Automated test and screens | Met |
| 9 | A backtest of three challengers is quick enough to wait for | Measured by hand | About 17 seconds on 8,000 rows on 9 December (4.5 seconds on 2,700 the day before) |
| 10 | Existing mortgage, onboarding, underwriting and loss mitigation tests stay green | Full test run | Met on 8 December, after one fix that was then retested on its own |
| 11 | A change that breaks a written limit cannot be accepted or exported | Automated test | Met |
| 12 | A loan's result is not used as evidence for larger terms | Automated test | Met |
| 13 | Suggestions are searched on earlier months and checked on later ones | Automated test | Met |

## 13. Limits and open items

**What the figures cannot show**

- Repayment results in the demo come from a stated formula. What the lab finds is what was put in.
- Applicants who never had a loan have no outcome; the estimate is likely optimistic.
- Whether customers would take the loan, and what a reviewer's judgment would be, are not modelled.

**Differences from the accepted plan, and gaps**

| Item | State |
|---|---|
| Saved copilot conversations | Not built |
| Choosing the goal of the suggestion search | Not built; it looks for more applications within limits |
| Word documents and scanned policy files | Not built; PDF with text only |
| Extra data columns for real banking data | Not built |
| Editing a saved draft's values or reason on screen | The server supports it; the screen does not. Make a new proposed change instead |
| Setting a rule's class when confirming it | The server supports it; the screen does not |
| Report sections for movement and segments | Stored with the report, shown only on the Backtests tab |
| Paging past the first 50 applications | Not on screen |
| Origin of a proposed change made from the Backtests tab | Recorded as manual, even if it began as a suggestion |
| Quotes from two-column PDF tables | Often marked `Unclear` for a person |
| A person's rating of the AI wording | The sheet is produced; the ratings are not filled in |
| Browser check of every screen action | Not completed |
| Charts and alerts on the AI steps | Set up by hand in LangSmith; not yet confirmed as set up. The AI quality judge is not used on lab output |

## 14. Delivery phases

| Phase | Content | State |
|---|---|---|
| 0 | Design notes, database, API description | Done |
| 1 | Rules for challengers, figures, guards, synthetic data, CSV import | Done |
| 2 | Data and backtest screens with application detail | Done |
| 3 | Analysis, suggestion search, AI advice | Done |
| 4 | Report, submit, review, export | Done |
| 5 | Copilot | Done |
| 6 | Scores on the AI steps | Built 16 December |
| 6 | Policy PDF reading and review | Done |
| 7 | Real-model run, wording fixes, full tests | Done |
| 8 | Review gaps: blocking guards, booked terms, earlier and later period, lab limits, AI evaluation, own permissions | Done |

**Suggested next phases** (not agreed)

| Next | Content |
|---|---|
| A | Saved conversations, search goals, Word and scanned documents, the screen gaps in section 13 |
| B | Real anonymised data, with the bank's own outcome words, and a check of the estimate against it |
| C | Ratings by a person on the AI evaluation sheet, then repeat after each prompt change |
| D | Release controls: shadow run, comparison after release, revert |
