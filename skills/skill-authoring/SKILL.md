---
name: skill-authoring
description: Write a reusable SKILL.md: when to use it, steps, output format and rules, learned from real tasks.
---
# Skill authoring
## A good SKILL.md has
- Frontmatter: `name` (lowercase, hyphens) and a one-line `description` that says what it does and when to use it.
- **When to use**: the situation, in one or two lines.
- **Steps**: numbered, each one something a model can actually do.
- **Output format**: an exact template or table.
- **Rules**: the limits and the mistakes it prevents.

## Process
1. Start from a real task that went well or badly. Write down what made the difference.
2. Keep it under about 60 lines. If it needs more, split it into two skills.
3. Remove anything the model already does well by default.
4. Test by running the skill on a fresh task and comparing the output.

## Rules
- New skills are proposed, not installed: the CEO approves them.
