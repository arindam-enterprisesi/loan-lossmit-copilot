# Feature Specification: Hybrid Guideline Search

**Feature Branch**: `feat/abhay/speckit-setup`

**Created**: 2026-12-02

**Status**: Draft

**Input**: User description: "The guideline assistant and the guideline researcher agent find the right passage even when a question is worded differently from the source, and still find exact section numbers and terms. Weak matches are dropped, and when nothing supports a question the answer is "no supporting passage found" with no model call. Citation checks stay as they are. If the embedding service is unavailable, keyword search still works. This implements Feature Design 5.5 and 5.8 and adds keyword search alongside embeddings. Success: the existing 16 evaluation questions still pass, and on a new set of reworded questions hybrid search finds more expected passages than keyword search alone. Basically Hybrid RAG for guideline research and the guideline assistant which combines both BM25 keywords retrieval and embedding."

## Context

Guideline search today matches words only. A question that uses other words than the source finds
nothing, even when a loaded passage answers it. On 2026-12-02, each of these returned no passage
from the 31 loaded passages:

- "Can money from a relative go toward the down payment?"
- "How do you count extra hours pay?"
- "What if one sheet of the account printout is absent?"
- "How old can a paycheck slip be?"
- "When can the lender begin to take the house after missed payments?"

This feature adds search by meaning and combines it with the existing word search. It implements
Feature Design 5.5 (embeddings, dropping weak matches, direct section lookup, citation checks) and
5.8 (evaluation report).

Terms used here: "word search" is keyword search, "search by meaning" is embedding search, and
"combined search" is the two together, also called hybrid search.

## Clarifications

### Session 2026-12-02

- Q: If one cut-off setting cannot do both, which matters more: never returning a passage for a
  question the sources do not cover, or finding passages for more reworded questions? → A: Strict.
  Every uncovered test question returns nothing, even if some reworded questions are then missed.
- Q: How many more reworded questions must combined search find than word search before the feature
  counts as done? → A: Half the gap. It finds at least half of the reworded questions that word
  search misses.
- Q: When should the guideline passages be prepared for search by meaning? → A: At startup. The app
  prepares new or changed passages when it starts, and still starts if the service is down.
- Q: If preparing the passages fails at startup and the service comes back later, how should search
  by meaning start working again? → A: Automatic retry. A later search triggers another attempt, no
  more often than a configured interval.
- Q: Who writes the reworded test questions and their expected passages? → A: Claude drafts them,
  and Abhay or Amogh reviews them. The reviewed set is fixed before any tuning.
- Q: The gift funds example in user story 1 cannot be met under the strict cut-off (research R2).
  Which example replaces it? → A: "How old can a paycheck slip be?"

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Ask in my own words (Priority: P1)

An underwriter or loss mitigation specialist asks the guideline assistant a question in everyday
words that differ from the wording of the source. The assistant finds the passages that deal with
the topic and answers with citations, as it does today.

**Why this priority**: This is the gap that makes the feature worth building. Today the person gets
"no supporting passage found" and may wrongly conclude the sources say nothing.

**Independent Test**: Ask the reworded questions in the assistant and check that an expected
passage is retrieved and cited.

**Acceptance Scenarios**:

1. **Given** the sources are loaded and prepared, **When** a user asks "How old can a paycheck
   slip be?", **Then** a passage on how recent a pay stub must be is retrieved and the answer
   cites it.
2. **Given** a user restricts the search to one source set, **When** they ask a reworded question,
   **Then** only passages from that set are retrieved.
3. **Given** a question no loaded source covers, such as "What are the requirements for jumbo
   loans?", **When** the user asks it, **Then** the answer is "no supporting passage found" and no
   answer-writing model is called.

---

### User Story 2 - Exact references and terms still work (Priority: P1)

A user names a section number or uses the exact term of a source and gets that passage, at least as
reliably as today.

**Why this priority**: Reviewers cite sections by number. Losing this would make search worse than
it is now.

**Independent Test**: Run the existing 16 evaluation questions and questions that name a section.

**Acceptance Scenarios**:

1. **Given** a question that names a section, such as "What does 1024.41(b) require?", **When** it
   is asked, **Then** that section is the first passage returned.
2. **Given** the 14 existing answerable evaluation questions, **When** they are run, **Then** each
   retrieves an expected passage.
3. **Given** the 2 existing questions with no supporting source, **When** they are run, **Then**
   neither retrieves any passage.

---

### User Story 3 - The research agents benefit too (Priority: P2)

When a copilot report is prepared, the guideline researcher searches for the rules behind each
finding and now finds passages even when its search wording differs from the source. Every other
agent step that searches the guidelines uses the same search.

**Why this priority**: Better research means fewer findings reported without guideline support. It
depends on the search from stories 1 and 2.

**Independent Test**: Run the researcher's search with reworded topics and check the returned
passage IDs; run a report and check that every cited passage was retrieved in that run.

**Acceptance Scenarios**:

1. **Given** a finding about a deposit with no documented source, **When** the researcher searches
   in words the source does not use, **Then** it receives the relevant passages with their IDs.
2. **Given** a search with no supporting passage, **When** the researcher receives the result,
   **Then** it is told "no supporting passage found" and states no rule from memory.
3. **Given** a report is prepared, **When** its citations are checked, **Then** every citation is a
   passage that a search in that run returned.

---

### User Story 4 - Search keeps working without meaning search (Priority: P2)

If the service that supports search by meaning is unavailable, slow or not set up, search carries
on with word matching and the user still gets a result.

**Why this priority**: A demo or a working day must not stop because one outside service does.

**Independent Test**: Make the service unavailable and run the evaluation questions; compare the
results with today's.

**Acceptance Scenarios**:

1. **Given** the service is unavailable, **When** a user asks a question, **Then** the result is
   what word search alone returns and no error is shown.
2. **Given** the service does not respond within the configured time limit, **When** a user asks a
   question, **Then** search continues with word matching.
3. **Given** a search ran on word matching only, **When** its record is inspected, **Then** it says
   so and gives the reason.
4. **Given** the service is unavailable while the app starts, **When** startup finishes, **Then**
   the app is running and search works on word matching.
5. **Given** the passages were prepared and have not changed, **When** the app starts again,
   **Then** none of them is prepared again.
6. **Given** preparation failed at startup and the service is available again, **When** a search
   runs after the retry interval, **Then** the passages are prepared without a restart and later
   searches use meaning again.

---

### User Story 5 - Show whether it is better (Priority: P3)

A team member runs the evaluation and sees word search, meaning search and combined search side by
side on the existing questions and on a set of reworded ones.

**Why this priority**: The claim that combined search is better has to be measured. It can only be
done once the search exists.

**Independent Test**: Run the evaluation and read the report.

**Acceptance Scenarios**:

1. **Given** both question sets, **When** the evaluation runs, **Then** it reports retrieval hit
   rate and no-support accuracy for each of the three kinds of search, question by question.
2. **Given** answers are included in the evaluation, **When** it runs, **Then** it also reports
   citation validity, as it does today.

### Edge Cases

- Search by meaning almost always finds something that is loosely related. Such matches must be
  dropped, so that questions outside the sources still return nothing.
- A passage found by both kinds of search appears once.
- A question names a section that is not in the chosen source set: it is not returned from outside
  that set.
- A source is added, changed or removed after its passages were prepared: search by meaning must
  never return an old version of a passage or a removed one.
- Some passages are prepared and others are not, or they were prepared with a different model:
  search falls back to word matching and records why.
- Several parts of the app start at the same time: each passage still ends up prepared once, with no
  duplicates.
- A very short or empty question, or one made only of common words, returns no passage.
- A passage or a question contains text that reads like an instruction: it is treated as data.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Search MUST combine matching by words and matching by meaning into one ranked list of
  passages.
- **FR-002**: The same search MUST serve the guideline assistant (general and case-aware), the
  guideline researcher and every other step that searches the guidelines.
- **FR-003**: A passage the question names by section MUST be returned first, within the chosen
  source set.
- **FR-004**: A passage MUST be dropped unless its word match or its meaning match passes the
  cut-off for that kind of match. The cut-offs MUST be set so that every uncovered evaluation
  question returns nothing, even if some reworded questions are then missed.
- **FR-005**: When no passage remains, the result MUST be "no supporting passage found" and no
  answer-writing model may be called.
- **FR-006**: Search MUST respect the chosen source set and MUST return no more passages than the
  configured limit.
- **FR-007**: The existing citation checks MUST stay in force: every citation is a retrieved
  passage, every quotation is an exact piece of it, every figure appears in a cited passage, and no
  decision wording is used.
- **FR-008**: When the app starts, it MUST prepare for search by meaning every passage that is new
  or has changed since it was last prepared, and every passage when the model has changed. Nobody
  has to run a separate step. The app MUST still start, and search by words, if preparation cannot
  be done. After a failed preparation, a later search MUST trigger another attempt, no more often
  than a configured interval and without holding that search beyond the configured time limit. A
  question MUST only be compared with passages prepared by the same model. When preparation has
  no passage to prepare, it MUST still send one passage as a throwaway question, so that the first
  real question is not slowed by opening the connection; a failure of this changes nothing.
- **FR-009**: If search by meaning cannot be used, for any reason, search MUST continue with word
  matching and MUST give the same results as word search alone.
- **FR-010**: Every search used for an answer or a report MUST record the passages returned, their
  scores, how each was found (section name, words, meaning), and whether search by meaning was
  unavailable.
- **FR-011**: Every cut-off, limit, weighting, time limit and retry interval MUST be a versioned
  setting labelled `illustrative` or `authoritative`.
- **FR-012**: Only guideline passages and search questions may be sent to the service that supports
  search by meaning; borrower documents and the case facts of a case-aware question MUST NOT be
  sent. A search question is what a person types or what the guideline researcher writes. The
  researcher MUST be told to search by topic, never by the case's figures or names. This is an
  instruction, not a check in code, and is accepted only because all borrower data is synthetic.
  Logs MUST NOT contain passage or question text.
- **FR-013**: The evaluation MUST include a set of reworded questions, with their expected passages,
  that has at least one rewording for each of the 14 answerable questions and at least 4 questions
  with no supporting source. Claude drafts the set; Abhay or Amogh MUST review the questions and
  expected passages, and the reviewed set MUST be fixed before any cut-off or weighting is tuned.
  A reworded question MUST ask for the same rule as its expected passages, in words the person
  asking would naturally use. It is judged on its wording and the passage text, never on what any
  search returns for it.
- **FR-014**: The evaluation MUST report retrieval hit rate and no-support accuracy for word search,
  meaning search and combined search.

### Key Entities

- **Guideline source**: a loaded publication or guide, with its title, kind, label and version.
- **Passage**: one section of a source, with a stable ID, heading and text. It is what search
  returns and what an answer cites.
- **Search representation of a passage**: what lets a passage be matched by meaning. It records the
  model used and the passage text it was made from, so a stale one can be detected.
- **Search record**: the passages returned for a question, their scores, how each was found and
  whether the search was word-only.
- **Evaluation question**: a question, its source set and the passages expected, or none.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 14 existing answerable questions retrieve an expected passage, and both existing
  questions with no supporting source retrieve nothing.
- **SC-002**: Of the answerable reworded questions for which word search retrieves no expected
  passage, combined search retrieves one for at least half (rounded up). It also loses no question
  that word search finds.
- **SC-003**: Every reworded question with no supporting source retrieves nothing. This takes
  priority over SC-002: a cut-off that finds more reworded questions but returns a passage for an
  uncovered one is not acceptable.
- **SC-004**: With search by meaning unavailable, results for every evaluation question are
  identical to word search alone, and no user sees an error.
- **SC-005**: Every sentence shown in an answer still carries at least one citation that passes the
  existing checks.
- **SC-006**: A reviewer can tell from the record of any search how each passage was found.

## Assumptions

- **Departure from the Feature Design**: 5.4 and 5.5 describe finding passages by embeddings only.
  This feature keeps word search alongside it. The team has agreed: Amogh's agreement was reported
  by Abhay on 2026-12-02. A second departure: 5.7 names a local vector library, and this feature
  keeps vectors in the project's Postgres database with pgvector, as the build plan already does.
- "No model call" in the input means no model is asked to write an answer. Preparing a question for
  search by meaning is itself a small model call.
- The sources stay as they are: the files in `data/sources` and the seeded Sample Investor A
  passages. Loading new publications is out of scope.
- No change to screens or to the API contract. Whether a search was word-only is recorded, not
  shown to the user.
- A passage is kept if either kind of match passes its cut-off, so that a good meaning match is not
  lost for sharing no words with the question.
- Fixing the reviewed reworded questions before tuning keeps the comparison fair. With so few
  questions and passages, the result indicates improvement for this demo only.
- The five questions under Context were chosen because word search fails on them, so they do not
  count towards SC-002.
- Searching borrower documents or case data by meaning is out of scope.
- Search by meaning depends on access to an embedding model. Access to one was confirmed on
  2026-12-02.
