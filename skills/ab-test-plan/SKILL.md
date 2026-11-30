---
name: ab-test-plan
description: Design a clean A/B test: hypothesis, variants, metric, sample size logic and stop rule.
---
# A/B test plan
## Steps
1. **Hypothesis**: "If we change X for audience Y, metric Z will move because R."
2. **Variants**: one change only. Control plus one challenger. Describe both exactly.
3. **Primary metric** and one guardrail metric (something that must not get worse).
4. **Sample and duration**: state the baseline rate, the smallest lift worth detecting, and that the test runs full weeks. If the data to compute sample size is missing, say what is needed instead of inventing numbers.
5. **Stop rule**: decide the end date and the decision rule before starting. No peeking to stop early on a good-looking day.
6. **Decision table**: win / lose / inconclusive and what happens in each case.

## Rules
- Never claim a result without data. Without data the output is a plan, not a finding.
