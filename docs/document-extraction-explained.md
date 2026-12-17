# How we read documents today, and whether d1 should replace Claude

Written 17 December 2026 from the code on branch `feat/abhay/routing`, and updated the same day after running
Claude and d1 on the same made-up documents.

## The short answer

1. **Getting the text off the page** is done without AI models like Claude: `pdfplumber` for normal PDFs,
   Tesseract for scans and photos.
2. **Understanding that text** is done by Claude Haiku 4.5: what kind of document it is, and which number is
   net pay, which is gross, and so on.
3. **Checking the values** is ordinary code, and a person makes every decision.

**Claude is more accurate, and d1 is close on most things.** d1 is far cheaper and faster, and did much better on
one very bad scan when it read the picture. For the demo, the plan to have d1 read documents, with Claude kept
for what d1 does badly, is in [d1-reader-plan.md](d1-reader-plan.md).

## 1. Today's flow

```mermaid
flowchart TD
    A["Staff or borrower uploads a file<br/>PDF, PNG or JPEG, up to 25 MB"] --> B["Stored, and a background job is queued"]
    B --> C{"Does the page already<br/>contain text?"}
    C -- "Yes" --> D["pdfplumber reads it"]
    C -- "No: scan or photo" --> E["Page is straightened and cleaned,<br/>then Tesseract reads it"]
    D --> F["Numbered lines with their place on the page<br/>p1-L1, p1-L2, ..."]
    E --> F
    F --> G["CLAUDE: what kind of document is this?"]
    G --> H{"Is Claude sure?"}
    H -- "No" --> I["A person picks the type"]
    H -- "Yes" --> J["CLAUDE: read the values<br/>each with its line number"]
    I --> J
    J --> K["Code: turn text into amounts and dates"]
    K --> L["Code: run the checks<br/>missing values, sums, page count"]
    L --> M{"Anything doubtful?"}
    M -- "Yes" --> N["Person confirms, corrects or rejects"]
    M -- "No" --> O["Ready"]
    N --> O
    O --> P["Code: completeness, income,<br/>assets, credit, reports"]

    classDef ai fill:#ffe2c4,stroke:#c25e00,color:#000
    class G,J ai
```

The two orange boxes are the only AI steps in reading a document.

## 2. The same flow, with one example

Daniel uploads a pay stub.

| Step | What happens | Who does it | Code |
|---|---|---|---|
| Upload | File type and size are checked, the file is stored, a job is queued | Code | [documents.py](../backend/app/services/documents.py) |
| Get text | Each line gets an ID and a box on the page. Table columns are rebuilt | `pdfplumber` or Tesseract | [ingestion.py](../backend/app/services/ingestion.py), [ocr.py](../backend/app/services/ocr.py) |
| Find the type | Reads the first 2 pages and says "pay stub". Applied only if certainty is high | Claude | [classification.py](../backend/app/services/classification.py), [classify@2](../backend/app/prompts/classify@2.md) |
| Read values | "Net pay is `2,083.61`, on line p1-L31, certainty high". Copied exactly as printed, never calculated | Claude | [extractor.py](../backend/app/services/extractor.py), [extract@3](../backend/app/prompts/extract@3.md) |
| Tidy | `2,083.61` becomes the amount 2083.61 | Code | [extraction.py](../backend/app/services/extraction.py) |
| Check | Gross 3,070.50 minus deductions 1,036.89 is 2,033.61, but the stub prints 2,083.61, so it is flagged (our test data has this error on purpose) | Code | [validation.py](../backend/app/services/validation.py) |
| Review | A person confirms or corrects. The original value is kept | Person | [review.py](../backend/app/services/review.py) |

The whole sequence is in [pipeline.py](../backend/app/services/pipeline.py). Which values are read for each
document type is set in [document_fields.yaml](../backend/config/document_fields.yaml).

**How "certainty" is decided** (in code):

- **Low:** the value was not found on the line Claude named, or Claude was unsure, or Tesseract was unsure of
  that line (below 0.80).
- **High:** found, Claude was sure, and the line was read clearly. Also anything a person has checked.
- **Medium:** everything else.

**Scans too poor to read** (code, no AI). Tesseract says how sure it is of each line. A page that averages
0.50 or less is flagged "too poor to read, upload a clearer copy", and the file is still processed. If every
page is like that, a borrower is told we could not read the file. The 0.50 is an illustrative setting in
[ingestion.yaml](../backend/config/ingestion.yaml), set from two poor made-up scans.

**Is anything missing?** Two different checks, both plain code:

- Inside one document: "Net pay wasn't found in this document."
- Across the case: "No pay stubs found", or only 1 of 2 months of bank statements.

Two more Claude calls happen later and are not part of reading a document: putting each bank transaction in a
category, and reading what the hardship letter says.

The design document also describes searching inside a case's documents. I found no code that does this.

## 3. What d1 is

Claude reads the lines and **writes** an answer. d1 does not write. You give it a list of fixed questions, and
for each it picks the answer out of the document and says how sure it is.

A real answer from our test:

```text
Question:  Read the gross pay            (type: number)
Answer:    2800, written "2,800.00", at this position in the text
           found 1.00, confidence 0.99
```

- **found:** is the value in the document?
- **confidence:** how sure is it about what it picked?

It can also pick a document type from a list, and answer yes or no.

## 4. Claude against d1, on the same documents

| Test | Claude Haiku 4.5 | d1.3 |
|---|---|---|
| Single values from clean PDFs (16 documents, 150 values) | **150** | 147 |
| Bank transaction rows, complete (92 rows) | **92** | 91 |
| Every other table (45 rows) | **45** | 39, plus 12 rows that should not be there |
| Which type of document (18 documents) | **17** | 16 |
| Photographed pay stub, through Tesseract (15 values) | 14 | 14 |
| Very bad scan, through Tesseract (13 values) | 1 | 0 |
| Very bad scan, reading the **picture** (9 dates and amounts) | 2 | **8** |
| Time per document | about 8 seconds | about 1 second |
| Cost to read the values of 18 documents | $0.17 | $0.0003 |

**How it was run.** Claude went through the app's own reading code and prompts. d1 got the same pages and one
question per value. Each was run once. Reading from the picture is not something the app does with either model
today. The deposit account on pay stubs is left out, because the app never asks Claude for it.

**Where they went wrong:**

- **d1 sometimes took too much.** Three names came back as "Daniel Reyes SSN XXX-XX-4821". The app's checks would
  **not** catch this, because that text really is on the page.
- **d1 struggled with two kinds of table.** Only 1 of 5 credit report accounts came out complete, and on pay
  stubs it added total and summary lines as if they were earnings or deductions.
- **On Tesseract's unreadable text**, Claude mostly answered "not there" (9 of 13), which is the safer mistake.
  d1 returned 8 wrong values, though it gave them a confidence of 0.00.
- **Reading the picture**, Claude put values against the wrong labels and misread digits (1,738 for 1,720).
- **One document type** was wrong for both: a utility bill called "proof of address". Claude said it was sure.
  d1 said it was not.

A statement in the test data says "Page 1 of 3" and has only 2 pages. Both models returned every row that was
there, and the app's page check exists to catch the missing one.

Separate tests of d1 alone: signed or not signed, 30 of 30 pages. Where on the bad scan each value sits: of 8
boxes, 3 were on the value, 1 partly and 4 off, so a value read from a picture can't yet point to its evidence.

## 5. What it means

| Job | With d1 |
|---|---|
| Single values | Close to Claude, far cheaper and faster |
| Bank statement rows and small tables | Close to Claude |
| Pay stubs and credit reports | Not yet |
| Choosing the document type | Close to Claude |
| Very bad scans | Promising, on one scan |
| Checks, sums, completeness | No change: already plain code |

In money, Claude costs about 1 cent a document and d1 would save nearly all of that: about $100 for every 10,000
documents.

The build plan, step by step, is in [d1-reader-plan.md](d1-reader-plan.md).

## 6. Before using d1 on anything real

**Real borrower documents must not be sent to it yet.** Liquid's terms let it train on what is submitted. Its
docs say paid endpoints keep nothing by default, but do not name the decisions endpoint.

The test set is also small and made up: 16 clean documents and 2 scans, all generated by us.
