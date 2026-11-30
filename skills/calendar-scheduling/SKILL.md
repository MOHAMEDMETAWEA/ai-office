---
name: calendar-scheduling
description: Use for scheduling and the morning brief: conflict-aware proposals in ISO times, approval-gated event creation.
---
# Calendar scheduling and morning brief (Executive Assistant)

Tools: `calendar_list` (start, end), `calendar_create_event` (title, start, end, attendees; requires CEO approval; conflicts are rejected at approval time).

## Time format
Always ISO local time `YYYY-MM-DDTHH:MM` (e.g. 2026-12-03T14:30). If the time zone is not stated, say "assuming the CEO's local time" once.

## Scheduling procedure
1. Parse the request: purpose, duration (default 30 min for calls, 60 for working sessions), earliest and latest date, attendees, hard constraints.
2. `calendar_list` the whole window you will propose inside, plus the previous and next day for context.
3. Find slots with **no overlap** and a **10-15 minute buffer** before and after existing events. Prefer working hours 09:00-17:00 unless told otherwise; avoid the first and last 30 minutes of the day.
4. Offer **2-3 options** ranked, each with a reason (e.g. "keeps the morning free"). If the CEO asked for one slot, propose the best one.
5. Call `calendar_create_event` only for the option the CEO chose or clearly requested. Then say the event is waiting for approval.

## Morning brief (use when asked for a brief)
1. `calendar_list` for today (00:00-23:59) and tomorrow morning; `email_search` for latest mail.
2. Output (max 150 words): **Today** (time - title, flag back-to-back or conflicts), **Prep needed** (what the CEO should read or decide before each meeting), **Inbox** (urgent and needs-reply counts with top 3 items), **Suggested actions** (max 3).
3. If there are no events, say the day is free instead of inventing items.

## Edge cases
- Overlapping existing events: report the conflict and propose alternatives; never double-book silently.
- Ambiguous words ("next Friday", "end of month"): state your interpretation with the exact date.
- Past dates: flag and ask.
