---
name: dataset-quality-audit
description: Audits a tabular dataset before modelling: profiling, missing data, duplicates, validity, leakage, labels, splits and PII, ending in a prioritised fix list and a readiness verdict.
version: 1
---
# Dataset quality audit

## When to use
Use before modelling, reporting or sharing a tabular dataset; when model results look too good or suspiciously bad; when two sources disagree; or when you inherit a dataset with unknown history.

## Collect first
Where the data came from and when, what one row means, the prediction target (if any), how it will be used, how it will be split into train and test, known quirks, and any privacy constraints.

## Procedure
### 1. Profile with the script
Call the tool `run_skill_script` with `script` set to `profile_csv` and `input` set to the CSV text; add `--target` and the column name to `args` when a prediction target exists. It reports row and column counts, ragged rows, duplicates, per-column type, missing rate, unique counts, numeric summaries and outliers, mixed types, padded or case-inconsistent categories, impossible negatives, email and phone-like values, constant and ID-like columns, and, with a target, possible leakage and class imbalance. The tool runs this skill's own `scripts/profile_csv.py` on the text you pass. For very large files add `--max-rows` to `args` and say that the profile covers a prefix.

### 2. Judge the findings along nine dimensions
1. **Provenance and definition:** a data dictionary exists; the unit of observation is clear; collection and extraction rules are known.
2. **Completeness:** missing rates by column and by group. Ask WHY values are missing (random, caused by another column, or caused by the value itself); the answer decides whether to drop, impute or model it.
3. **Validity:** types, ranges, formats, allowed categories, units. Compare against the data dictionary, not just against the data.
4. **Uniqueness:** exact duplicates, near-duplicates (same entity with small differences), key integrity.
5. **Consistency:** cross-field rules (end after start, totals equal parts, country matches currency), consistent categories and spelling, consistent units across sources.
6. **Timeliness and drift:** time span, gaps, changes in distribution or definitions over time.
7. **Label quality** (supervised tasks): class balance, rare classes, label noise (sample 50 labelled rows and check them), annotator agreement, label definition changes.
8. **Leakage and split sanity:** see `references/leakage-checklist.md`: features unavailable at prediction time, columns derived from the label, duplicates across train and test, group or time leakage.
9. **Privacy and fairness:** personal data, sensitive attributes, proxies, under-represented groups, consent and retention.

### 3. Verify suspicious findings by hand
Open 10 raw rows for every high finding. Scripts flag patterns; you decide whether they are real errors.

### 4. Decide an action for each finding
Fix at source, clean in the pipeline (document the rule), keep and flag, or exclude. Prefer fixing at the source. Never silently drop rows: log counts and reasons.

### 5. Recommend a split strategy
Random split only if rows are independent. Use group splits when rows from one entity (customer, patient, device) could appear on both sides, time-based splits for forecasting or drifting data, and stratification for rare classes. Fit all imputers, scalers and encoders on the training part only.

### 6. Verdict
Ready / Ready after fixes / Not ready, with the three actions that matter most.

## Output format
Use `references/audit-report-template.md`: verdict, dataset description, findings table (severity, column, evidence, impact, fix, owner), leakage review, split recommendation, privacy notes, what was NOT checked.

## Pitfalls
- Trusting a clean profile: it shows well-formed values, not true values.
- Imputing before splitting (leaks information from the test set).
- Treating ID-like columns as features.
- Dropping rows with missing values without checking whether the missingness carries signal or bias.
- Random splits on grouped or time-ordered data.
- Reporting accuracy on imbalanced classes.
- Copying personal data into reports: show masked examples only.
- Assuming the script covers everything: it does not check truth, label correctness, overlap between train and test, or relationships between tables.

## Files in this skill

Reference files ship with the skill. Read one with the tool `load_skill_file`: `name` is `dataset-quality-audit`, `path` is the file below.
- `references/audit-report-template.md`
- `references/leakage-checklist.md`

Scripts ship with the skill and are run for you by the tool `run_skill_script`; you never execute them directly.
- `scripts/profile_csv.py`
