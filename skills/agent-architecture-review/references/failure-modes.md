# Failure-mode checklist

| Event | Questions to ask | Healthy answer |
|---|---|---|
| Tool timeout | Retry? How many times? Is the action idempotent? | bounded retries with backoff, idempotency key, clear error to the model |
| Malformed model output | Who validates? What happens next? | schema validation, one repair attempt, then a safe failure |
| Tool returns too much | Is output truncated? Does the model know? | size cap with a note and a way to page |
| Tool returns nothing | Does the model treat empty as success? | explicit empty-result message |
| Duplicate success | Could a retry duplicate a payment, email or record? | idempotency keys, check-before-write |
| Partial success | Is there a rollback or a compensating step? | transaction boundaries, saga-style compensation |
| Repeated identical calls | Is there loop detection? | repeat counter that stops the run |
| Wrong tool chosen | Are descriptions distinct? Are there overlapping tools? | merge or sharpen tools; add examples |
| Context overflow | What is dropped first? | explicit policy: summarise, retrieve or fail loudly |
| Model upgrade | Is behaviour re-tested? | regression suite gates the switch |
| Provider outage | Fallback model or queue? | fallback plus user-visible degraded mode |
| Prompt injection via content | See the threat-model skill | architecture-level controls |
| Cost spike | Budget per run and per user? | hard caps and alerts |
