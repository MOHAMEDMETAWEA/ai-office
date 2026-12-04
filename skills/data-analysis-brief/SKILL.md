---
name: data-analysis-brief
description: Use when turning a question and a dataset description into an analysis plan and an honest findings summary.
version: 2
---
# Data analysis brief

## When to use
Someone asks a data question and you need a clear plan and a summary that does not overclaim.

## Inputs
- The question
- Dataset description (columns, size, source)
- Any known data problems

## Output
Analysis plan, then findings: Question, Data used, Method, Findings, Confidence, Caveats, Next step.

## Steps
1. Restate the question as something measurable.
2. List the columns and checks needed (missing values, duplicates, outliers).
3. Pick the simplest method that answers it.
4. Report findings with numbers, then say how confident you are and why.
5. List caveats and one next step.

## Rules
- Do not claim causation from correlation.
- Use only numbers present in the data you were given.
- Say 'cannot tell from this data' when that is true.

## Example
Finding: 'Churn is 4.1% in plan A vs 6.3% in plan B (n=1,200). Plans differ in tenure, so this is not proof plan B causes churn.'
