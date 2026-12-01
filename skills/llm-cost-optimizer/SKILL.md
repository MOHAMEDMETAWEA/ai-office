---
name: llm-cost-optimizer
description: Cuts LLM cost and latency with measurement first: token and cost breakdown, ranked levers (caching, trimming, routing, batching, retries, fine-tuning) and a quality-safe rollout.
version: 1
---
# LLM cost optimizer

## When to use
Use when an LLM feature is too expensive or too slow, before scaling traffic, when choosing between models or fine-tuning, or when finance asks for a forecast and a budget.

## Collect first
Requests per month (and growth), average and 95th-percentile input and output tokens, split of input into system prompt, retrieved context, history and user text, models and current prices (the user must supply them: prices change), retry and failure rates, latency targets, quality metric and an evaluation set, which calls are interactive versus can wait.

## Procedure
### 1. Measure before touching anything
Log per request: feature, model, input tokens by component, output tokens, latency, cache hits, retries, outcome. Compute cost per request, per feature and per user. Identify the top three cost drivers (usually long shared prefixes, oversized retrieved context, verbose outputs, retries, or a premium model used for easy requests). If measurements do not exist, adding them is step zero.

### 2. Model the baseline and the levers with the script
Get an example config by calling the tool `run_skill_script` with `script` set to `cost_model` and no `input`. Replace EVERY illustrative number with real figures, then call it again with `input` set to your JSON config. It prints the baseline, the saving of each lever alone, an approximate combined saving, and fine-tuning payback. The tool runs this skill's own `scripts/cost_model.py`, which only does arithmetic on your inputs; it contains no prices.

### 3. Rank levers by saving, risk and effort
Details and risks per lever: `references/levers.md`. Typical order of attack:
1. **Fix waste:** retries without backoff, duplicate calls, calls whose result is unused, runaway loops (add step and cost caps).
2. **Prompt caching:** put stable content first (instructions, tool definitions, reference text), variable content last; measure the real hit rate.
3. **Trim input:** shorter system prompt, fewer or smaller retrieved chunks, summarise history, remove unused tool definitions.
4. **Control output:** concise formats, structured fields instead of prose, sensible maximum output length.
5. **Route by difficulty:** a cheaper model for easy requests with a confidence or validation check and fallback to the stronger model.
6. **Batch or defer:** non-interactive work through asynchronous or batch interfaces at a discount.
7. **Cache results:** exact-match first; semantic caching only with strict similarity thresholds and for low-risk content.
8. **Specialise:** fine-tune or distil only when volume and stable task definition justify it; compute break-even first.

### 4. Protect quality
Before each lever, define the quality metric and run the evaluation set on baseline and candidate. Ship only if quality is within the agreed tolerance (use a paired comparison, not eyeballing). Roll out gradually (5% -> 25% -> 100%) with automatic rollback on quality or error alarms.

### 5. Latency
Stream output, parallelise independent calls, shorten the critical path, cut input size (it drives time-to-first-token), reduce output length, pre-warm caches, use smaller models for steps on the critical path. Track p50 and p95, not averages.

### 6. Governance
Budgets per feature and per user, alerts at 50/80/100% of budget, hard caps for runaway protection, a monthly review of top spenders, and a price-change checklist for when providers change rates.

## Output format
Return: current cost structure (table), baseline and forecast, ranked levers with estimated saving, risk and effort, the quality-test plan, a rollout plan with rollback conditions, and the assumptions you had to make (flag every price or hit rate that is not measured).

## Pitfalls
- Optimising without measurement.
- Using list prices from memory instead of the user's current numbers.
- Assuming a cache hit rate you have not measured.
- Routing to a cheap model without a fallback or quality check.
- Savings that quietly reduce answer quality and cost more later in support.
- Fine-tuning before trying prompt, caching and routing.
- Forgetting retries, tool calls and agent loops in the bill.
- Combining the savings of separate levers by simple addition: they interact.

## Files in this skill

Reference files ship with the skill. Read one with the tool `load_skill_file`: `name` is `llm-cost-optimizer`, `path` is the file below.
- `references/levers.md`
- `references/measurement-checklist.md`

Scripts ship with the skill and are run for you by the tool `run_skill_script`; you never execute them directly.
- `scripts/cost_model.py`
