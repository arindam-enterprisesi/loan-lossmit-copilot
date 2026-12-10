# Guideline sources (Feature Design 5.3)

The guideline assistant (`backend/app/rag`) loads every `*.md` file here, plus the Sample Investor A
passages seeded in `backend/app/db/demo/guideline_passages.json` (Feature 8 cites them).

Each file starts with a front-matter block (`id`, `title`, `kind`, `label`, `version`, `publisher`,
`url`, `notice`), then one `## <section id> | <heading>` block per passage. A passage's ID is
`<file id>.<section id>`, and that ID is what answers, findings and conditions cite.

**Two kinds of file.**

- **Regulation X (`regulation-x-1024-*.md`) is the regulation's own text, labelled `authoritative`.**
  12 CFR 1024.35, .36, .39, .40 and .41 are copied from the eCFR for one pinned date (the `version`
  line says which). Do not edit these by hand: run `uv run python -m app.rag.ingest.ecfr` from
  `backend/` (add `--date YYYY-MM-DD` to pin a date) and review the diff. The eCFR is an unofficial
  copy of the Code of Federal Regulations, so confirm with the official edition before relying on a
  passage. Each paragraph is one passage, with its labels as the ID (`reg-x-1024-41.b`). A paragraph
  over `max_passage_words` is split into its parts (`reg-x-1024-41.c.1`, `.c.2.iv`), so there is no
  `reg-x-1024-41.c`; a citation of "1024.41(c)" is read as any passage under `c.`.
- **Everything else is labelled `illustrative`.** These are short paraphrases written for the demo
  from the publishers' public guides, not the publishers' text, so no figure in them may be relied
  on. To replace one with the publisher's text: download it, keep its section structure, set
  `label: authoritative` and its real `version` (or "as of" date), and keep the section IDs where
  the topic is the same.

The evaluation (`uv run python -m app.rag.evaluate`) checks that the expected sections are still
found.

## Passage metadata: topics and links

A passage's heading may be followed by one comment that says what the passage is about and how it
connects to others. It is optional, and a passage without one loads as before.

```
## LO-1 | Variable income history
<!-- topics: uw.income.variable; overrides: fnma-sg.B3-3.1-01.variable, fhlmc-guide.5303.1 -->
```

| Key | Meaning |
|---|---|
| `topics` | What the passage is about, from the list in `backend/config/rag_topics.yaml` |
| `parent` | The passage this one is a part of (a full ID, or a section of the same source) |
| `overrides` | The lender's own rule replaces or tightens these passages |
| `implements` | This passage applies something these passages leave to the reader |
| `refers_to` | This passage points the reader to these passages |
| `supersedes` | This passage replaces these passages in a later version |
| `effective` | An ISO date: when the text took effect |
| `verified_on` | An ISO date: when a person last compared the passage with its source |

Separate keys with `;` and several values with `,`. A link names a passage by its full ID.

Check the corpus with `uv run python -m app.rag.lint` (from `backend/`). It fails on a link to a
passage that does not exist, an unknown topic, a bad date, a passage that is its own ancestor, and an
`authoritative` source with no URL or as-of version. It warns on a passage that is very long or whose
`verified_on` date is old. Add `--coverage` to list the flag codes and checklist items that no passage
covers yet.

## Concepts and aliases

`concepts.yaml` lists the concepts the assistant knows: the phrase the guides use ("debt-to-income
ratio"), the aliases people use ("DTI"), a broader concept, and the passages about it. Before a
question is searched, an alias is replaced by the phrase; a matched concept's passages (and those of
its broader concept) can be added to the answer's passages. A person writes this file and reviews it
in a PR; a model never edits it. `uv run python -m app.rag.lint` checks that every passage and broader
concept exists and that no alias belongs to two concepts.

The same links and concepts can be copied into Neo4j for the assistant to read:
`uv run python -m app.services.graph.rebuild --rulebook` (from `backend/`). The files stay the source of
truth, and the assistant uses the same links from memory when Neo4j is off.
