---
name: ab-test-plan
description: Use when designing a clean A/B test: hypothesis, variants, metric, sample size logic and stop rule.
version: 2
---
# Ab test plan

## When to use
You want to test a change and need a plan that avoids false wins.

## Inputs
- The change to test
- Primary metric and current baseline
- Traffic per week

## Output
A plan: Hypothesis, Variants, Primary metric, Guardrail metrics, Sample size logic, Duration, Stop rule, Decision rule.

## Steps
1. Write the hypothesis as 'If we change X, metric Y will move by Z because...'.
2. Define control and variant and what stays equal.
3. Pick one primary metric and 1 to 2 guardrails.
4. Estimate sample size from baseline and minimum detectable effect, showing the formula.
5. Fix duration and the stop rule before starting.

## Rules
- No peeking and stopping at the first good number.
- Run at least one full weekly cycle.
- If traffic is too low for the effect, say so.

## Example
Hypothesis: 'A shorter signup form lifts completion from 32% to 36%.' Stop rule: fixed 14 days or 4,000 users per arm.
