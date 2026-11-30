---
name: research-digest
description: Use when producing a sourced, skimmable digest of recent developments with actions.
version: 2
---
# Research digest

Use for scheduled or on-demand "what changed recently" briefings. Combine with claim-verification for the verification rules.

## Procedure
1. Define scope in one line: topic, time window (default last 24-72 hours or last 7 days), audience.
2. Collect candidates from several independent sources; prefer primary announcements (release notes, official blogs, papers) over commentary.
3. Score each candidate: **Impact** for this team (high/medium/low) x **Confidence** (confirmed/likely/unverified). Keep only high or medium impact.
4. Deduplicate: one item per underlying event.

## Output format (max ~500 words)
**Top line:** the one thing the CEO must know today.
**Items (max 6):** for each -
- Headline (<= 12 words)
- What happened (1-2 sentences, with date)
- Why it matters to us (1 sentence)
- Source: title, URL - Status: CONFIRMED / LIKELY / UNVERIFIED
**Watchlist:** things rumoured but not confirmed.
**Recommended actions (max 3):** concrete, owner-assignable.

## Quality bar
- Every item has a date and a source; no source means it goes to Watchlist or is dropped.
- No hype words. Numbers with units. Separate facts from your inference ("Inference: ...").
- If nothing important happened, say so in one line instead of padding.
- No live web access in this deployment? Say it at the top and mark every item UNVERIFIED.
