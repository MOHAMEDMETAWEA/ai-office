# Data audit report template

**Verdict:** Ready / Ready after fixes / Not ready. Three top actions.
**Dataset:** source, extraction date, rows, columns, row definition, target, intended use.
**Method:** profile script version and options, manual checks done (how many rows inspected).

## Findings
| ID | Severity (High/Med/Low) | Column or scope | Evidence (counts, examples masked) | Impact | Fix | Owner |
|---|---|---|---|---|---|---|

## Leakage review
Feature-by-feature table for suspicious columns: available at prediction time? yes/no/unknown.

## Split recommendation
Strategy, reason, stratification, how preprocessing is fitted.

## Privacy and fairness notes
Personal data found, handling advice, groups with little data.

## Not checked
List everything outside the scope (truth of values, label correctness, referential integrity between tables, drift after the extraction date).
