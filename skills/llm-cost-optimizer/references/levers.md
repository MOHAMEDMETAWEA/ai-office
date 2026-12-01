# Levers in detail

| Lever | How it saves | Main risk | How to verify |
|---|---|---|---|
| Remove waste (retries, duplicates, loops) | fewer calls | hiding real errors | call counts per user action before and after |
| Prompt caching | cheaper repeated prefix tokens, lower latency | low hit rate if the prefix changes; cache expiry | measured hit rate; cost per request |
| Trim input | fewer input tokens | losing needed context | eval-set quality; ablation per removed part |
| Limit output | fewer output tokens (usually the pricier side) | truncated or too-terse answers | quality plus truncation rate |
| Model routing | cheap model for easy cases | misrouting hard cases | accuracy by difficulty slice; fallback rate |
| Batch or async | provider discounts for non-urgent work | delay | deadlines met |
| Exact-match result cache | zero cost for repeats | stale data | TTL and invalidation tests |
| Semantic cache | saves near-duplicate queries | wrong answer served for a similar but different question | strict threshold, review sampled hits |
| Fine-tuning or distillation | cheaper, faster specialised model | training cost, maintenance, drift | break-even from the script, quality gap on holdout |
| Self-hosting | lower unit cost at very high volume | operations cost, utilisation | include staff and idle capacity in the model |

## Heuristics
- The output side is often priced higher per token than the input side: shorter answers can matter more than shorter prompts.
- Stable prefix first, volatile content last: caching works on prefixes.
- Measure the 95th percentile: a few very long requests can dominate the bill.
- Re-run the model after every pricing change.
