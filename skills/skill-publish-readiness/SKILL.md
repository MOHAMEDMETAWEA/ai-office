---
name: skill-publish-readiness
description: Reviews a SKILL.md or skill pack before publishing: trigger-focused description, structure, standalone scripts, scan-friendly content, test protocol, listing copy, plus a structural lint script.
version: 1
---
# Skill publish readiness

## When to use
Use when someone is about to publish, sell or share a skill (a folder with `SKILL.md`, optionally scripts and references) or a pack of skills, or when an existing skill triggers badly, gets bad reviews or is rejected. Marketplace rules change: always re-read the current rules of the marketplace you target. The packaging notes below reflect Agensi's public documentation at the time this skill was written.

## Procedure
### 1. Define the job and the buyer
One sentence: "This skill makes an agent do X for Y so that Z." If you cannot write it, the skill is too broad. A skill teaches one job; related jobs belong in a pack.

### 2. Write the description first
It is the only text always visible to the agent, so it decides when the skill loads. Pattern: what it does + when to use it + the key outcome, 1-2 sentences, 80-250 characters. Weak: "Helps with data." Strong: "Audits a CSV for missing values, duplicates, leakage and PII, then returns a prioritised fix list."

### 3. Frontmatter
Required: `name`, `description`. Recommended so the listing form can fill itself: `summary`, `version`, `tags`, `keywords`, `use_cases`. Use kebab-case names (they are shown as words) and check that the name is not already taken.

### 4. Body structure (target 1,500-6,000 characters)
Sections: when to use, inputs to collect, procedure with numbered checkable steps, output format, pitfalls and limits, a short example if the format is hard to describe. Be specific and testable ("table with columns X, Y", "max 8 words") rather than "be concise". Explain WHY for non-obvious rules. Keep long material in `references/` files and link them with backticked relative paths.

### 5. Scripts (only when code beats prose)
Use a script for exact arithmetic, parsing or statistics that a model would otherwise approximate. As documented by Agensi, scripts run unchanged from a temporary file and cannot read other files in the package, so: keep each script standalone, embed any data it needs, keep logic under about 20 KB, use only the standard library, and describe usage in a docstring and in `SKILL.md`. Executables, bundled dependency folders and images or PDFs the agent must read are not accepted or not readable.
Make scripts boringly safe: read-only unless the task requires writing, no network calls, no deletion, no remote code fetching, no obfuscation, deterministic output, clear errors. State every side effect in `SKILL.md`.

### 6. Content that trips automated or human security review
Keep out: secrets or realistic-looking keys, personal data, hidden or encoded instructions, instructions telling an agent to ignore its rules or reveal its configuration, commands that download and run remote code, broad deletion commands, requests to send data to outside addresses. When you must discuss attacks (for a security skill), describe categories and goals instead of pasting working attack strings.

### 7. Test before you submit
Use the protocol in `references/test-prompts-template.md`: 10 prompts that SHOULD trigger the skill, 10 that should NOT, 5 vague or messy ones, 3 hostile or odd inputs, run in at least two different agents. Record failures and fix the description or steps. Then call the tool `lint_skill` with the skill's name (`all` checks the whole library). It runs this skill's own `scripts/skill_lint.py`; it checks structure only.

### 8. Listing copy
Use `references/listing-copy-template.md`: a title in plain words, a one-line promise, who it is for, what is inside, an honest "what it does not do", a worked example, and a changelog. Honest limits reduce refunds and bad reviews.

### 9. Pricing and packaging thoughts
Free skills build reputation; paid skills need a clear outcome and proof. One focused skill per listing is easier to understand; a pack suits a workflow with several steps. Check the marketplace's minimum prices and fees in its current docs. Prices are your decision; use competing listings as evidence rather than guesswork.

### 10. Legal and ownership
Ship only what you own or are licensed to sell. Do not include client or employer material, confidential data, copied text or third-party scripts without permission and licence terms. Check any agreement with an employer or client about work you produced for them.

### 11. Maintain
Version every change, write release notes, keep a list of known limitations, and re-test after model or agent updates.

## Output format
Return: readiness verdict, lint results, a table of problems (severity, file, fix), improved description and frontmatter, the test-prompt list, draft listing copy, and a list of items only the owner can verify (ownership, real-agent tests).

## Pitfalls
- Vague descriptions that never trigger, or trigger on everything.
- A giant body that buries the procedure; no output format.
- Scripts that depend on files, packages or network access.
- Promises the skill cannot keep (guaranteed results, "replaces a lawyer").
- Treating a lint pass as proof of quality: only real runs in real agents prove that.

## Files in this skill

Reference files ship with the skill. Read one with the tool `load_skill_file`: `name` is `skill-publish-readiness`, `path` is the file below.
- `references/listing-copy-template.md`
- `references/test-prompts-template.md`

Scripts ship with the skill and are run for you by the tool `run_skill_script`; you never execute them directly.
- `scripts/skill_lint.py`
