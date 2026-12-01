# Scorecard template

Scale: 0 absent or harmful, 1 weak, 2 adequate, 3 strong. A 0 or 1 on reliability, security or termination is a launch blocker for anything with side effects.

| # | Dimension | Evidence observed | Score | Fix (one line) | Effort (S/M/L) |
|---|---|---|---|---|---|
| 1 | Task decomposition | | | | |
| 2 | Tool design | | | | |
| 3 | State and memory | | | | |
| 4 | Control flow and termination | | | | |
| 5 | Context management | | | | |
| 6 | Reliability | | | | |
| 7 | Human in the loop | | | | |
| 8 | Observability | | | | |
| 9 | Evaluation | | | | |
| 10 | Cost and latency | | | | |
| 11 | Security | | | | |
| 12 | Operations | | | | |

Total out of 36. Rough reading: below 18 not production-ready, 18-26 fixable with a focused plan, above 26 mature. The total matters less than the lowest three scores.

## Evidence rules
Cite a file, a trace id, a metric or a transcript line for every score. Write "not provided" instead of guessing.
