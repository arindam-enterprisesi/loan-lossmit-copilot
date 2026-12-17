# Plan: d1 reads our documents

**Status:** all six steps done. A pay stub uploaded in the running app was read by d1. 17 December 2026.
**Design section:** Feature Design 1.5, the Classify and Extract calls. Only the reader changes. Upload, text
extraction, checks and review stay as they are. Background:
[document-extraction-explained.md](document-extraction-explained.md).

## Goal

In the demo, d1 reads documents in place of Claude Haiku wherever it has passed a test. Claude stays: it is
chosen per document type by a setting, and it takes over when a d1 call fails.

The demo uses made-up documents only.

## What we measured before building

| Test | d1 | Claude |
|---|---|---|
| Single values (150) | 147 | 150 |
| Bank transaction rows (92) | 91 | 92 |
| Pay stub earnings and deductions rows (24) | 22, plus 12 rows that should not be there | 24 |
| Credit report accounts (5) | 1 | 5 |
| Other small tables (16 rows) | 16 | 16 |
| Document type (18) | 16 | 17 |

## What the built reader does

33 made-up documents, including three Barbados applicants' job letters, IDs, proofs of address, payslips and
statements. Run it again with `uv run python -m app.evaluation.reader_eval` (under half a cent).

| Test | d1 |
|---|---|
| Single values | 242 of 242 |
| Table rows, without the credit report | 139 of 139, none extra |
| Credit report accounts and other rows | 7 of 10 |
| Document type | 31 of 33. The other 2, utility bills, go to a person |
| Missing page | Found the one there is, no false alarms |

The reading rules were adjusted until these documents came out right, so expect lower on new layouts. Claude was
not run again on this larger set.

## Which reader each type gets

| Document type | Reader |
|---|---|
| Bank statement, pay stub, tax return, W-2, mortgage statement, mortgage application, hardship letter, job letter, national ID, proof of address | d1 |
| Credit report | Claude: d1 gets accounts wrong |
| Passport, benefits letter, expense bill | Claude: no test document, or no field list |

## How it will work

```mermaid
flowchart TD
    A["Numbered lines from pdfplumber or Tesseract"] --> B["d1: what type is it?"]
    B --> C{"Confident?"}
    C -- "No" --> P["A person picks the type"]
    C -- "Yes" --> S{"Setting: who reads this type?"}
    P --> S
    S -- "Claude" --> CL["CLAUDE reads it, as today"]
    S -- "d1" --> D["d1: one question per value,<br/>one per table column"]
    D --> E["Code: find the line, join rows,<br/>drop totals, set certainty"]
    D -- "call fails" --> CL
    E --> K["Same checks and review as today"]
    CL --> K

    classDef ai fill:#ffe2c4,stroke:#c25e00,color:#000
    classDef d1 fill:#d6e8ff,stroke:#1f5fbf,color:#000
    class CL ai
    class B,D d1
```

## What we have to build around d1

Claude returns these by itself. d1 does not.

| Need | How |
|---|---|
| **Which line a value came from** | d1 gives its position in the text, and code turns that into the line ID. Worked in every test |
| **How sure it is** | Code turns d1's scores into high, medium or low. Single values have `found` and `confidence`; table cells only `found`. The limits are set from measurements and labelled illustrative |
| **Table rows** | One question per column, joined by line. For accounts printed over several lines, a value joins the account above it |
| **Total and summary lines** | Code drops lines labelled total, gross or net pay, and a name repeated on a later page with no current amount |
| **Amounts in the right column** | For pay stubs and bank statements, code reads each cell by its column heading, so d1 only says which lines are rows. A deposit or withdrawal heading gives the sign |
| **Extra text in a value** | Code keeps one cell, and cuts an identity number printed after a name |
| **Missing pages** | The existing page-number check stays. Add one yes or no question for other signs |

Weak points that remain:

- **d1's scores do not reliably show its mistakes.** The names it got wrong with "SSN" attached scored high.
  Code now cuts that text, but another mistake of this kind could also show as high.
- **New layouts.** Column reading relies on headings listed in the settings. A table with other headings falls
  back to d1's own answers.
- **Scans and photos** still go through Tesseract first, so its misreadings carry through, as with Claude.

## Files

| File | What it holds |
|---|---|
| `backend/config/document_reader.yaml` | Which types d1 reads, model, certainty limits, column headings, total lines |
| `backend/app/llm/reader.py` | Settings, and asking d1 about numbered lines |
| `backend/app/llm/decider.py` | One retry when the service is busy |
| `backend/app/services/d1_reader.py` | The d1 type chooser and field reader, with Claude as fallback |
| `backend/app/evaluation/reader_eval.py` | The comparison |
| `backend/tests/...` | Unit tests, and upload-to-review tests with a stand-in and with the real d1 |

No database change, no API contract change, nothing in `frontend/`. The switch is `DOCUMENT_READER=d1` or
`claude` in `.env`; with neither, Claude reads.

## Steps

| Step | Work | Done when | State |
|---|---|---|---|
| 1 | Comparison in the repo, with the untested types | It runs as one command | Done |
| 2 | Single values, line IDs, certainty | At least 147 of 150 | Done: 242 of 242 |
| 3 | Table rows, total and summary lines | Bank at least 91 of 92, pay stubs no extra rows | Done: all rows, none extra |
| 4 | Setting, fallback to Claude, pipeline | Tests pass with it off; a document reaches review with it on | Done |
| 5 | Document type with d1 | At least 16 of 18, unsure ones to a person | Done: 31 of 33, 2 to a person |
| 6 | Try it in the running app | You have seen it work, then the demo setting is switched on | Done: a pay stub, all 43 values right |

## Later, not in this plan

- Reading bad scans from the picture (8 of 9 in one test, but d1 cannot yet show where each value is).
- Sorting bank transactions into categories and reading the hardship letter, which are separate Claude calls.
- Real borrower documents.
