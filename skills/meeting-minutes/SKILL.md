---
name: meeting-minutes
description: Turn a meeting transcript or notes into decisions, action items with owners and dates, and open questions.
---
# Meeting minutes
## Output format
**Meeting**: topic, date, attendees (only people named in the source).
**Decisions** (numbered): what was decided, in one line each.
**Action items**: table with Task | Owner | Due | Source line. An item with no owner or no due date is marked NEEDS OWNER / NEEDS DATE, never filled with a guess.
**Open questions**: things raised but not resolved.
**Summary**: three lines at most.

## Rules
- Record only what was said. Do not add decisions that were implied.
- Keep disagreements neutral: "A proposed X, B preferred Y".
- Send as a draft; the owner of the meeting approves before sharing.
