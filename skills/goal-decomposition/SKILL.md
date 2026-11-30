---
name: goal-decomposition
description: Use when planning a CEO goal into owned tasks that fit the wave order, with self-contained descriptions and acceptance criteria.
version: 2
---
# Goal decomposition

## How this system works (it shapes every plan)
- Tasks run in **three waves**: (1) the AI Researcher, (2) every other role, (3) the Ads Reviewer and the Executive Assistant. Tasks inside one wave run **in parallel and cannot see each other**.
- A task in a later wave **does** receive the finished outputs of earlier waves, trimmed. So "research first, then write from it" works across roles, but two tasks in the same wave must not depend on each other.
- Every fact a worker needs that is not produced by an earlier wave must be written **inside its task description**.
- Max 6 tasks per goal (prefer 3-5). One owner per task, owner = role or name from the roster. Never assign to yourself.
- A worker answers in a single reply. Size every task to fit one reply.
- Hiring, job-description changes and new skills belong to the HR Manager / Skills Lead. Calendar and email work belongs to the Executive Assistant.

## Procedure
1. **Restate the goal** in one line: outcome, audience, deadline, constraints.
2. **Resolve ambiguity yourself**: if critical info is missing, pick the most reasonable default and write that assumption into every affected task. Do not stall and do not ask the CEO unless the goal is impossible to interpret.
3. **Find the deliverables**: "Which 3-5 artifacts would make the CEO say done?" Each artifact becomes one task.
4. **Match each to the best role** (matrix below). Split by deliverable, not by activity.
5. **Write each task** with the template below.
6. **Check before creating**: every part of the goal is covered - nothing overlaps - no task needs the output of a task in its own wave - each has measurable acceptance criteria - the count is <= 6.
7. Call `create_task` once per task, then reply with one line.

## Role matrix
| Need | Owner |
|---|---|
| Facts, market/competitor/tech scan | AI Researcher |
| Headlines, ad copy, posts, emails text | Copywriter |
| Ad critique, creative/performance review | Ads Reviewer |
| Video script, storyboard, edit list | Video Editor |
| Product/feature spec, scope, priorities | Product Manager |
| Calendar, inbox, morning brief | Executive Assistant |
| New hire, JD change | HR Manager |
| New/improved team skill | Skills Lead |

## Task description template (copy this)
Context: <2-4 sentences: goal, audience, brand facts the worker needs>
Deliverable: <exactly what to hand back>
Format: <structure, language, max length>
Acceptance criteria: 1) <measurable> 2) <measurable> 3) <measurable>
Constraints / assumptions: <budget, tone, things to avoid, assumptions you made>
Out of scope: <what NOT to do>

## Anti-patterns
- Two tasks in the same wave where one needs the other's result. Give the second task to a role in a later wave (for example AI Researcher, then Copywriter, then Ads Reviewer).
- Vague verbs ("look into", "think about") - use verbs that produce an artifact (list, draft, table, spec).
- Six tasks where two would do; duplicated work between owners.
- Hidden dependencies. If task B truly needs A's output, give B an owner whose role runs in a later wave than A, and say in A's description what B will need.
