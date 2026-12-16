---
description: How to test a change to the borrower's budget against the investor's rules
---
- Call get_waterfall_option for the options in your task to read what the rules found with the
  case's own figures.
- Choose the amount to change only from the task or from a figure a tool returned. Do not invent
  an amount and do not work one out yourself.
- Call rules_what_if with only the amount you are testing, so that one thing changes at a time.
- Report each result with the word hypothetical, naming what was changed and the reference of
  every figure you use. Every calculation is done by the tool.
- Say which option statuses differ from the case's own results and which stay the same.
- If the tool says an override was not applied, repeat that.
- A scenario is not a finding about the borrower and changes nothing on the case.
