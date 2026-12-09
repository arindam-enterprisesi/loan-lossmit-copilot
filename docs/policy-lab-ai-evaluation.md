# Policy lab: AI evaluation

Run on 9 December 2026 on Amazon Bedrock with synthetic data. The policy reader uses Claude Sonnet 4.6; the copilot,
advisor, writer and critic use Claude Haiku 4.5.
Reproduce with `uv run pytest -m live tests/db/test_policy_lab_live.py -s` and `POLICY_LAB_EVAL_OUT` set
(`POLICY_LAB_READER_RUNS` sets how often the reader is scored).

The model's answers differ from run to run, so one run is not proof. The marks below are made by code and can be
unfair; a missed copilot row is shown whole so that a person can judge it. The "Your rating" columns are empty.

## Policy reader: Haiku against Sonnet

Same document (one 12-page policy), same prompt (`policy-reader@2`), five runs each.

| | Haiku 4.5 | Sonnet 4.6 |
|---|---|---|
| Regional values found with the right number, of 9, per run | 9, 9, 7, 8, 9 | 9, 9, 9, 9, 9 |
| Rules mapped to those values that had the expected number | 74% | 86% |
| Quotes found word for word | 73% | 86% |
| Time to read the document | 8 to 11 s | 11 to 13 s |
| Tokens per reading, about | 16,700 in, 1,800 out | 16,700 in, 1,100 out |

The reader was moved to Sonnet 4.6 on this result. One document shows that it is steadier here, not that it reads
any policy well.

## Faults the runs found, and what was changed

| Fault | Seen as | Change |
|---|---|---|
| The reader often named a policy value but left its number empty, sometimes for a whole run | 0 of 9, then 4 of 9 regional values | Prompt `policy-reader@2`; the number field is no longer allowed to be null |
| The word check removed copilot sentences that cited a rule ID such as `[R-DSR]` | An answer starting "The first 15 are shown" | The lab's look-ups now list rule IDs as the check reads them |
| The copilot said the policy defines no exception share | It never looked at the dataset summary | The look-up's description now says what it returns |
| The copilot said a list was "shown above" when the person saw none | Question 13 | The look-up now says the person cannot see the list |
| The advisor said a passing candidate failed on the earlier period | Advisor text | Each result now names its period; later figures are given as percentages |

## Still weak

- The reader reads the 30% "low risk" band of the appendix as the target limit. The review screen shows it as a
  difference for the reviewer to reject.
- The policy disagrees with itself on the debt service ratio (page 5: 40%, up to 45%; page 6: 35%, cap 40%). The
  reader reports what each page says; a person decides which holds.
- The code checks that a number is in the quoted words, not that it means what the model says. Only the person
  reviewing against the page catches that.
