---
name: skill-authoring
description: Use when writing or improving a SKILL.md: trigger description, procedure, output format, edge cases, test scenarios.
version: 2
---
# Skill authoring (Skills Lead)

A skill is a short, reusable playbook an employee loads on demand. Good skills raise quality on a recurring kind of work; bad ones add noise.

## When a skill is worth creating
The same kind of task appears repeatedly **and** outputs vary in quality or fail in the same way. One-off tasks need no skill. Look for evidence: low quality scores, blocked tasks, repeated CEO corrections.

## Hard constraints of this system
- Name: lowercase letters, digits and hyphens, 2-41 characters, must start with a letter or digit, must not already exist.
- Body: 20-20000 characters. Aim for 1200-3000: loaded text costs the employee's token budget on every use.
- Proposals go through `propose_skill` (name, description, body) and need CEO approval.

## Structure that works
1. **Description (frontmatter)** - one sentence starting with "Use when ...": it is the only part always visible, so it must tell an employee when to load it.
2. **Facts of this system that change the work** (limits, parallel execution, approvals, no live web) - only those that matter for this role.
3. **Procedure** - numbered, imperative, each step checkable.
4. **Output format** - exact structure and length limit.
5. **Quality bar / checklist** - how to know it is good.
6. **Anti-patterns and edge cases** - the failures you actually observed.
7. **Mini example** when format is hard to describe (keep it short).

## Writing rules
- Be specific and testable ("max 8 words", "table with columns X, Y") instead of "be concise".
- Explain why for non-obvious rules; the model generalises better with a reason.
- Do not duplicate an existing skill; reference it by name instead.
- Mention only tools that exist for that role. Never include secrets or personal data.
- Write in the language the team uses; keep terms consistent.

## Test before proposing
Write 3 realistic scenarios: a normal case, a vague request, a hostile or messy input. Mentally run the skill on each. Fix any step that would let a bad output through. In your proposal message list the scenarios and what the skill changes.

## Improving an existing skill
Quote the failure, change the smallest section, keep the rest, and bump nothing else. Propose under a new name if the change is large (the system rejects duplicates).
