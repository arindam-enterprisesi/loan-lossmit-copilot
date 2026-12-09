# Policy lab (personal loan credit policy testing)

Built 8 Dec 2026 inside Personal Banking (`/personal-banking/policy-lab`). It is item L1 of
[product-plan.md](product-plan.md). A credit policy person sees how today's unsecured personal loan policy performs on
past applications, tests changes against it, and sends a change to a second person for review.

Full detail: [functional specification](fsd-policy-lab.md) · [technical specification](tsd-policy-lab.md).

**It never changes the policy in force.** An accepted change is exported as config files that a person applies.

## Who does what

| Part | Done by |
|---|---|
| Rules, arithmetic, figures, guards, comparisons, candidate changes | Code (the same `personal_loan.evaluate` as underwriting) |
| Reading rules out of an uploaded PDF | AI, checked by code, confirmed by a person |
| Picking among tested candidates and saying why | AI, checked by code |
| Report summary, benefits and risks | AI writer and critic, checked by code |
| Answering questions | AI with read-only tools; sentences with unknown figures or IDs are removed |
| Accepting a change | A second person |
| Applying it | A person, by hand |

## Screens

| Tab | What it does |
|---|---|
| Policy | Rules, values, clause text, class, version history |
| Documents | Upload a policy PDF, check the rules read from it, draft a challenger |
| Data | Create synthetic applications or import a CSV; quality report |
| Analysis | Why applications stop; suggested changes |
| Challengers | Change values by hand or from a suggestion |
| Backtests | Today against up to five challengers; open any application |
| Reviews | Impact report, submit, second-person review, export, print |

The copilot panel is on every tab. Its chat is not saved.

## Result groups

`Cannot check` → `Outside policy` → `Needs an exception` → `For review` → `No exceptions found`.
**Within limits** means one of the last two.

Failed identity, fraud or sanctions checks stay `Outside policy`, and an unrecorded identity, fraud, sanctions,
employer or borrowing check stays `Cannot check`, under every challenger.

## What can be changed

`backend/config/policy_lab.yaml` gives each policy value a class. Mandatory values (age, the 45% ceiling, document
ages, pensionable age) are refused by the server. The optimiser never loosens the money-left minimum, score bands,
tenure or arrears values; a person may test them. Regional values are flagged "needs a change to the regional policy".
Only values can be tested: a new kind of rule needs code.

## Guards

Exceptions at most 5%, no single reason above 2% and loans above today's 40% line at most 3% (v0.9 §5): a change that
breaks one of these **cannot be accepted or exported**. Lowering the money-left minimum or raising the estimated bad
rate warns, and the reviewer must acknowledge it and say why. A limit today's policy already misses reads "Already over
the limit, not made worse". A small sample reads "Not enough evidence".

## Booked terms and the later period

A loan booked on another amount or term than asked is judged on what was booked. The last 12 months of data are held
back: suggestions are searched on the earlier months and checked on those. A challenger can only try values inside the
lab limits in `policy_lab.yaml`.

## What the figures cannot show

- Repayment data is **synthetic**: what the lab finds in it is what the generator put in.
- Applicants who never had a loan have no outcomes. Their estimate assumes they behave like similar loans that were
  made, which is likely optimistic. It is for the portfolio only, never for a person.
- Take-up and a reviewer's judgment are not modelled.
- v0.9 itself asks for 24 to 36 months of real loss data before a limit changes.

## Using real data

Import a CSV in the same shape as the template (Data tab). Columns that name a person (name, ID number, address,
email, phone, account number) are refused. If more than 5% of rows have errors the dataset cannot be tested.

## Applying an accepted change

1. Reviews tab → `Export the change` and download the files.
2. Replace the matching files in `backend/config/credit_policy`.
3. Update golden tests that assert the old values, then restart the API and worker.
4. The lab records the new version; runs made before it show "out of date".

## Not finished

- Saved copilot chats, a choice of search goal, and Word or scanned policy files are not built.
- AI wording can still be loose: read it against the figures, which come from code. Scored results are in
  [policy-lab-ai-evaluation.md](policy-lab-ai-evaluation.md).
- Quotes from two-column tables in a PDF often fail the exact-quote check and show as `Unclear` for a person.
- The suggestion search takes a few minutes on a laptop.
- Not every screen action has been checked in a browser.
- The lab does not support reverting a policy from the screen.

## Code

`backend/app/services/policy_lab/`, `backend/app/agents/policy_lab/`, `backend/app/api/routers/policy_lab.py`,
`frontend/src/components/lending/policy-lab/`, migration `0045_policy_lab`, API under `/lending/policy-lab`.
