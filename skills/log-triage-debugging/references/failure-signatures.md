# Failure signatures

| Pattern in logs or metrics | Likely cause | Quick check |
|---|---|---|
| Timeouts rising together across many callers | downstream slowdown, exhausted pool, network issue | downstream latency and saturation; connection pool metrics |
| "pool exhausted" or "too many connections" | leaked connections, slow queries holding them, traffic spike | open-connection count over time; long-running queries |
| Error rate grows after a deploy time | bad release or config | diff the release; roll back a canary |
| Same error repeating at fixed intervals | scheduled job, token expiry, cache TTL | compare interval with cron and expiry settings |
| Bursts that multiply (each failure triggers retries) | retry storm without backoff or jitter | retry settings; request count per original request |
| Memory climbs steadily then restarts | leak or unbounded cache or queue | heap trend; size of caches and queues |
| Works for some users or regions only | data-dependent bug, shard issue, locale, permissions | compare failing and passing inputs |
| Fails only under load | race condition, lock contention, limits | reproduce with concurrency; check locks and thread pools |
| Garbled text or decode errors | encoding mismatch | bytes of a failing sample; declared encodings along the path |
| Time-related oddities | clock skew, time zones, daylight-saving changes | compare timestamps across hosts |
| Slow page with many similar queries | N+1 queries | count queries per request |
| Auth errors starting suddenly | expired credential or certificate, rotated secret | expiry dates; recent rotations |
| Disk-full or file-handle errors | log growth, leaked descriptors | disk and descriptor counts |

Always confirm with a second signal (metric, trace or a controlled experiment) before declaring a cause.
