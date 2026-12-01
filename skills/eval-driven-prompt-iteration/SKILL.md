---
name: eval-driven-prompt-iteration
description: Improves prompts and model choices with a measured loop: task spec, eval set, scoring, one change at a time, paired statistics that say whether a change really helped, and a regression suite.
version: 1
---
# Eval-driven prompt iteration

## When to use
Use when a prompt, system message, few-shot set, tool description or model choice must be improved or compared, or when a change "feels better" and someone must prove it. Also for model migrations and for building a prompt regression suite.

## Procedure
### 1. Write the task spec first
One paragraph: input, output, audience, constraints. Then a checklist of 3-7 binary requirements ("returns valid JSON", "cites only provided sources", "under 120 words", "asks a clarifying question when X is missing"). If you cannot score an output, you cannot improve it.

### 2. Build the eval set
- 50-100 examples to start; 200+ for subtle differences. Fewer than 20 can only give hints.
- Slices: typical cases (60%), hard or ambiguous (20%), edge and messy inputs (15%), cases that must be refused or deferred (5%).
- Source from real inputs where possible. Remove personal data. Keep a frozen holdout (20-30%) that you look at only before shipping.
- Store as one file per version with ids, input, optional reference output and slice tag.

### 3. Choose scoring (cheapest reliable method first)
1. Programmatic checks (format, schema, length, forbidden strings, exact match, unit tests of generated code).
2. Binary rubric items scored by a model judge, with a quote required for each pass. Calibrate against 30-50 hand labels before trusting it; report agreement.
3. Human review of a sample, always for the final decision.
Avoid 1-10 scales: they are noisy. Score each requirement separately and average them.

### 4. Baseline
Run the current prompt on the dev set 2-3 times if outputs are random; note run-to-run variation. That variation is the smallest difference you can ever trust.

### 5. The loop (one change at a time)
Hypothesis ("failures cluster on ambiguous inputs because the prompt never says what to do when X is missing") -> one change -> run on the same dev examples -> compare with `scripts/paired_compare.py` -> decide -> log it (`references/experiment-log.md`).
Compare: write per-example scores as JSON lines `{"id": "e1", "a": 1, "b": 0}` and call the tool `run_skill_script` with `script` set to `paired_compare` and `input` set to those lines; or pass the two lists in `args` as `["--a", "1,0,1", "--b", "1,1,1"]`. Add `--lower-is-better` to `args` for cost or latency. The tool runs this skill's own `scripts/paired_compare.py`.
Decision rule: adopt B only if the interval excludes zero, no important slice got worse, and cost and latency are acceptable. Otherwise keep A.

### 6. Read the failures
Averages hide patterns. Sort the losses, read 15 of them, name the pattern, and let it drive the next hypothesis. Typical fixes: add the missing rule, add a counter-example, restructure the prompt, split the task, add a validation-and-repair step.

### 7. Guard against overfitting
Rotate fresh examples into dev every few rounds, never tune on the holdout, prefer general rules over example-specific patches, and re-test on a paraphrased copy of the dev set.

### 8. Robustness checks before shipping
Paraphrased inputs, reordered fields, extra whitespace, very long and very short inputs, another language, missing optional fields, and benign but odd content. Compare to the baseline with the same script.

### 9. Ship with a regression suite
Freeze the eval set and scores per prompt version. Every future prompt, model or tool change must re-run it. Record prompt version, model name and parameters with each result.

### 10. Model migration checklist
Re-run the full eval set on the new model; compare per slice; re-tune only what regressed; check output format drift, refusal behaviour, length, latency and cost; run the holdout once; plan a rollback.

## Prompt structure checklist
Role and goal; context in labelled sections; the task as numbered requirements; output format with an example; explicit handling of missing or conflicting information; clear separation of instructions from data; a short list of what NOT to do; for structured output, validate and repair once. Patterns and when they help or hurt: `references/prompt-patterns.md`.

## Output format
Report: question, setup (set sizes, scoring, judge agreement), results table (means, difference, interval, wins and losses per slice), top failure patterns, decision and next experiment. State sample size honestly.

## Pitfalls
- Judging by three transcripts.
- Changing several things at once, so nothing can be attributed.
- Re-using the same examples until the prompt memorises them.
- Trusting a model judge you never calibrated.
- Calling a gain real when n is small or the interval includes zero.
- Ignoring cost, latency and refusal rates.
- Shipping without a holdout or a regression suite.

## Files in this skill

Reference files ship with the skill. Read one with the tool `load_skill_file`: `name` is `eval-driven-prompt-iteration`, `path` is the file below.
- `references/experiment-log.md`
- `references/prompt-patterns.md`

Scripts ship with the skill and are run for you by the tool `run_skill_script`; you never execute them directly.
- `scripts/paired_compare.py`
