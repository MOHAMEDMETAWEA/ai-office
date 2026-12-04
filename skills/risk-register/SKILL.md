---
name: risk-register
description: Use when listing project risks with likelihood, impact, early warning signs, an owner and a concrete response.
version: 2
---
# Risk register

## When to use
A project, launch or migration needs its risks written down and owned.

## Inputs
- Project description and timeline
- Known constraints and dependencies
- Team roles for owner names

## Output
A table: risk, likelihood (1 to 5), impact (1 to 5), score, early warning sign, owner, response (avoid, reduce, transfer, accept), trigger.

## Steps
1. Brainstorm risks across people, scope, schedule, technology and external factors.
2. Score likelihood and impact from 1 to 5 and multiply.
3. Describe an early warning sign you could observe for each risk.
4. Assign one owner per risk and a concrete first action.
5. Sort by score and mark the top 3.

## Rules
- Write risks as 'if X then Y', not as vague worries.
- Never invent facts about the project. Mark unknowns NEEDS INFO.
- Every risk gets an owner.

## Example
If the vendor API changes before launch, the integration breaks: likelihood 3, impact 4, score 12. Warning: no changelog reply by week 2.
