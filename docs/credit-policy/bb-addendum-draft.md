# Barbados personal loan addendum and rate sheet (illustrative draft)

## Appendix A: Barbados personal loan addendum (illustrative, confirmed for demo)

> A separate document from the base policy.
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
