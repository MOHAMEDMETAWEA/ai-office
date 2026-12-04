---
name: incident-postmortem
description: Use when writing a blameless incident postmortem: timeline, impact, root cause (5 whys), what went well, and owned follow-up actions.
version: # incident-postmortem: listing

**Short pitch:** Turn messy incident notes into a clear, blameless postmortem with a sourced timeline and owned action items.

**Best for:** engineering leads, SRE and support teams who need a postmortem written the same day.

**Example use:** Paste the chat export and alert log from last night's outage. You get a summary, a timeline, a root cause with five whys, and 5 action items with owners. Gaps are marked NEEDS INFO instead of guessed.

---
# Incident postmortem

## When to use
An outage, data issue or failed launch needs a written review the team can learn from.

## Inputs
- Incident notes, logs or chat export
- Start, detection and end times (with time zone)
- Who was involved and who owns follow-ups

## Output
A postmortem document: Summary, Impact, Timeline, Root cause, Contributing factors, What went well, What went badly, Action items (owner, due date, type).

## Steps
1. Write a 3-sentence summary: what broke, for whom, for how long.
2. Build the timeline from the evidence, one line per event with time and source.
3. Quantify impact only with numbers you were given (users, minutes, money).
4. Ask 'why' up to five times, stopping at a cause the team can change.
5. List actions as prevent, detect or mitigate, each with one owner and a date.
6. Mark every gap in the evidence as NEEDS INFO.

## Rules
- Blameless: describe systems and decisions, never blame a person.
- Never invent times, numbers or causes. Separate fact from hypothesis.
- Every action item has an owner and a due date, or it is marked NEEDS OWNER.

## Example
Timeline line: '14:07 Alerts fire on checkout latency (source: monitoring export).' Action: 'Add a canary check before each deploy (prevent, owner: Karim, due Dec 18).'
