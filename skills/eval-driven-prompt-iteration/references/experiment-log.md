# Experiment log template

| # | Date | Hypothesis | Change (one only) | Dev n | Mean A | Mean B | Diff and 95% interval | Slices that got worse | Decision | Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | | | | | | | | | adopt / reject / more data | |

## Example row
1 | 2026-03-02 | Failures cluster on inputs with a missing date | Added a rule: when the date is missing, ask one clarifying question | 80 | 0.71 | 0.80 | +0.09 [+0.02, +0.16] | none | adopt | read 12 losses: 9 were model guessing a date

## Rules
Record the exact prompt text or its version hash, model name, temperature and other parameters, eval-set version, judge version and its agreement. A result without these cannot be reproduced.
