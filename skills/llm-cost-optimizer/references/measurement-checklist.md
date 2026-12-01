# Measurement checklist

Per request log: timestamp, user or tenant id (hashed), feature, model, prompt version, input tokens (system, tools, retrieved, history, user), output tokens, cache read and write tokens if provided, latency (first token and total), retries, status, quality signal if available.

Dashboards: cost per day by feature and model; cost per successful task; tokens per request percentiles; cache hit rate; retry rate; top 20 requests by cost; latency percentiles; error rate.

Alerts: daily spend above 150% of the trailing average; one user above a fixed share of total spend; cache hit rate drop; retry rate spike; any single request above a token ceiling.

Data hygiene: store token counts and metadata, not raw prompts, unless you have a retention policy and consent.
