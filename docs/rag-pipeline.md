# How the guideline assistant's RAG pipeline works

RAG (retrieval-augmented generation) means: **find the relevant guideline text first, then let the AI
answer only from that text.** This page covers the guideline assistant (Feature Design 5).

> **Current status.** Search by meaning is switched on beside keyword search (`retrieval: hybrid` in
> [`backend/config/rag.yaml`](../backend/config/rag.yaml)) as a **demo setting**. Its cut-off, 0.27,
> is **not tuned**, and the reworded question set has not yet been reviewed by a person. All settings
> are **illustrative**.
>
> To use search by meaning, bring the database up to date (`uv run alembic upgrade head`) and have
> access to the embedding model on Amazon Bedrock. Without either, keyword search answers on its own.

## Diagram

```mermaid
flowchart TD
    subgraph PREP["Preparation: when the app starts"]
        F["Guideline files<br/>data/sources"] --> P["Split into passages<br/>one per section"]
        P --> K["Keyword index<br/>in memory"]
        P --> E["Embedding model: Amazon Titan v2<br/>turns each passage into numbers"]
        E --> DB[("Postgres<br/>rag_chunks table")]
        DB --> V["Meaning index<br/>in memory"]
    end

    subgraph ASK["When someone asks a question"]
        Q["Question + chosen sources"] --> S1["1. Section lookup<br/>is a section named?"]
        Q --> S2["2. Keyword search<br/>do the words match?<br/>coverage 0.45 or more"]
        Q --> S3["3. Meaning search<br/>is the meaning close?<br/>score 0.27 or more"]
        S1 --> M["4. Combine and rank<br/>at most 6 passages"]
        S2 --> M
        S3 --> M
        M --> N{"Any passage<br/>found?"}
        N -- No --> NS["No supporting passage found<br/>the AI is not called"]
        N -- Yes --> L["5. AI writes short sentences,<br/>each citing a passage"]
        C["Case facts<br/>only if a case is attached"] --> L
        L --> CH["6. Code checks every sentence"]
        CH -- "none pass" --> NS
        CH -- "some pass" --> A["Answer with citations"]
        NS --> AU[("Audit log")]
        A --> AU
    end

    K -.-> S2
    V -.-> S3
```

## Preparation

1. The guideline files are split into passages, one per section.
2. Each passage is indexed by its words (keyword search).
3. Each passage is also turned into a list of numbers, called an **embedding**, that represents its
   meaning. Embeddings are saved in the `rag_chunks` table, so only new or changed passages are
   processed again.

## Answering a question

| Step | What happens |
|---|---|
| 1. Section lookup | A section named in the question, such as "1024.41(b)", is fetched directly. |
| 2. Keyword search | Finds passages that use the question's words (BM25). A passage is dropped if its matched words carry less than 0.45 of the question's total word weight. |
| 3. Meaning search | Finds passages that say the same thing in other words. The question is turned into an embedding and compared with every passage's embedding. A passage needs a similarity of 0.27 or more. |
| 4. Combine and rank | Named sections come first. Keyword matches are always kept, and meaning matches fill the remaining places, up to 6. Passages found both ways tend to rank higher (reciprocal rank fusion). |
| 5. AI answer | The language model sees only those passages, plus case facts if a case is attached, and writes short sentences with citations. |
| 6. Checks | Code removes sentences that fail (see below). The screen says how many were removed. |

## The checks on each sentence

A sentence is removed if it:

- cites nothing, or cites a passage that was not retrieved;
- quotes text that is not an exact piece of a cited passage, or quotes too much;
- uses a number that no cited passage contains (the name of a cited regulation, such as
  "12 CFR 1024.41", is not counted as a number);
- uses decision wording.

If every sentence is removed, the result is "no supporting passage found".

## Example: "How old can a paycheck slip be?"

1. No section is named.
2. Keyword search finds nothing, because the guidelines say "pay stub".
3. Meaning search finds the Freddie Mac pay stub passage (similarity 0.304) and the Fannie Mae one
   (0.271).
4. The AI writes how recent a pay stub must be, citing those passages.
5. The sentences pass the checks and are shown with their citations.

With search by meaning switched off, this question gets "no supporting passage found".

## Safety rules

- **The checks are done in code**, not by the AI.
- **Case facts are not used for searching** in the guideline assistant. They go only to the answering
  step. Where an agent writes its own search question, it is instructed to search by topic and leave
  out the case's figures and names. That is an instruction, not a check in code.
- **If meaning search is unavailable** (still preparing, timed out or a service error), keyword search
  answers on its own and the reason is recorded.
- **Every model call goes through the LLM gateway**, and every question is written to the audit log.

## Known limits

- **Differently worded questions can be missed.** The sources are short paraphrases.
- **Abbreviations can be missed.** "What is DTI?" finds nothing, while "What is the debt-to-income
  ratio?" is found.
- **The similarity cut-off is not tuned.** In a trial, a relevant passage scored 0.271 and a question
  the sources do not cover scored 0.267. The margin around 0.27 is very small, so a question the
  sources do not cover may still get an answer built on a loosely related passage.
- **Each question stands alone.** Earlier questions are not remembered.
- **Only guidelines are searched**, not borrower documents.

## Where the code is

| File | What it does |
|---|---|
| [`sources.py`](../backend/app/rag/sources.py) | Loads the guideline files and splits them into passages |
| [`store.py`](../backend/app/rag/store.py) | Section lookup, keyword search and retrieval |
| [`meaning.py`](../backend/app/rag/meaning.py) | Embeddings and search by meaning |
| [`vectors.py`](../backend/app/rag/vectors.py) | Storing the embeddings |
| [`hybrid.py`](../backend/app/rag/hybrid.py) | Combining and ranking the results |
| [`answer.py`](../backend/app/rag/answer.py) | The AI answer and its checks |
| [`rag.yaml`](../backend/config/rag.yaml) | The settings |

More detail: "Guideline retrieval (Feature 5)" in [`architecture.md`](architecture.md).
