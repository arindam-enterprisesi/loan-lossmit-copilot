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
        Q["Question + chosen sources"] --> AL["0. Alias rewrite<br/>DTI becomes<br/>debt-to-income ratio"]
        AL --> S1["1. Section lookup<br/>is a section named?"]
        AL --> S2["2. Keyword search<br/>do the words match?<br/>coverage 0.45 or more"]
        AL --> S3["3. Meaning search<br/>is the meaning close?<br/>score 0.30 or more"]
        S1 --> M["4. Combine and rank<br/>at most 6 passages"]
        S2 --> M
        S3 --> M
        M --> N{"Any passage<br/>found?"}
        N -- No --> NS["No supporting passage found<br/>the AI is not called"]
        N -- Yes --> GX["4b. Add linked passages<br/>overrides, refers to, parent,<br/>concept; at most 3 more<br/>same source set only"]
        GX --> L["5. AI writes short sentences,<br/>each citing a passage"]
        C["Case facts<br/>only if a case is attached"] --> L
        L --> CH["6. Code checks every sentence"]
        CH -- "none pass" --> NS
        CH -- "some pass" --> A["Answer with citations"]
        NS --> AU[("Audit log")]
        A --> AU
    end

    K -.-> S2
    V -.-> S3
    G[("Links and concepts<br/>from the same files:<br/>memory, or the Neo4j copy")] -.-> GX
    CO["concepts.yaml"] -.-> AL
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

## What is searched, and what the model is asked

The question is searched as typed, except for two kinds of word that are left out of the search (the
model still gets the question as typed):

- the attached case's borrower names, and near misses of them ("whitefield" for "Whitfield"), because
  no guide uses a name and search counts a word that no source uses against every passage;
- "eligible", "eligibility", "qualify" and their forms, because no guide answers them and the system
  never states them (rule 3); left in, they only pull in passages that happen to use the word.

A question that asks whether a borrower meets a condition ("is X eligible for a repayment plan") is
answered with what the passages require, cited, and, with a case attached, a list of facts to check
(prompt `answer@3`). It is never answered with a verdict. "No supporting passage found" is for a
question that no passage speaks to.

## The checks on each sentence

A sentence is removed if it:

- cites nothing, or cites a passage that was not retrieved;
- quotes text that is not an exact piece of a cited passage (a quotation longer than
  `max_quote_chars` is not a reason to remove the sentence: the quotation is dropped and the
  sentence stays, with its citation and figure checks);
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
- **Abbreviations are handled only for the ones in `data/sources/concepts.yaml`.** "What is DTI?" is
  rewritten to "debt-to-income ratio"; an abbreviation nobody listed is still missed.
- **The similarity cut-off is still not tuned.** It is 0.30 with one vector per sentence
  (`passage_text: sentences`), chosen from a sweep on 2026-12-10 (`python -m app.rag.evaluate --sweep`).
  No setting passed every condition: lower cut-offs find more reworded questions but let questions
  the sources do not cover return a passage. The reworded set is still unreviewed.
- **Regulation X text repeats itself.** In the eCFR text most passages say "complete loss mitigation
  application", so plain-word search ranks the right passage lower than it did on short paraphrases.
- **Each question stands alone.** Earlier questions are not remembered.
- **Only guidelines are searched**, not borrower documents.

## Aliases and linked passages (guideline-graph-rag)

Two steps wrap the search; both are switched by `alias_expand` and `graph_expand` in `rag.yaml`.

- **Alias rewrite, before searching.** `data/sources/concepts.yaml` lists concepts: the phrase the
  guides use, the aliases people use, a broader concept, and the passages. "What is DTI?" is searched
  as "What is debt-to-income ratio?". The alias is replaced, not appended, so the question keeps its
  length and the 0.45 coverage cut-off is not thrown off. It is plain string matching: no model and
  no Neo4j. A person writes and reviews the list; a model never edits it.
- **Linked passages, after ranking.** A passage can say what it `overrides`, `implements`,
  `refers_to` or `supersedes`, and its `parent` (metadata comment, see `data/sources/README.md`). For
  each hit the assistant adds passages linked to it, plus the passages of a matched concept and its
  wider concept, up to `expand_limit` (6) and `max_hops` (3) away. A linked passage is added only if
  it is in the question's source set, and nothing is added when search found nothing, so "no
  passage, no model call" still holds. The model sees a line such as `Link: this passage overrides
  [1]` (prompt `answer@3`); every sentence is still checked by the same code, and may only cite
  passages it was shown. The search record keeps IDs and relations, never text.
- **Where the links come from.** The same files, held in memory (`app/rag/links.py`) or in a Neo4j
  copy (`app/services/graph/`) when `NEO4J_URI` is set. The copy is derived: rebuild it with
  `python -m app.services.graph.rebuild --rulebook`. If Neo4j is down or slower than
  `graph_query_timeout_seconds`, the in-memory links answer and the record says why
  (`links: memory:timeout`). With one hop, a dictionary would give the same answers; Neo4j is here
  because the team asked for it, and for two-hop chains, impact queries and a visual map later.
- **Agents.** The researchers' `search_passages` tool calls the same `retrieve()`, so linked
  passages arrive there with their relation and enter the allowed-citation list like any hit.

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
| [`concepts.py`](../backend/app/rag/concepts.py), [`concepts.yaml`](../data/sources/concepts.yaml) | The alias rewrite |
| [`links.py`](../backend/app/rag/links.py) | Links between passages, in memory |
| [`lint.py`](../backend/app/rag/lint.py) | Corpus checks: links, topics, concepts, coverage |
| [`ingest/ecfr.py`](../backend/app/rag/ingest/ecfr.py) | Builds the Regulation X files from the eCFR |
| [`services/graph/`](../backend/app/services/graph) | The Neo4j copy of the links: builder, loader, queries |

More detail: "Guideline retrieval (Feature 5)" in [`architecture.md`](architecture.md).
