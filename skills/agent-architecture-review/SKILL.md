---
name: agent-architecture-review
description: Reviews the architecture of an LLM agent or multi-agent system: pattern fit, tool design, state, control flow, reliability, observability, evaluation and cost, with a scorecard and a redesign plan.
version: 1
---
# Agent architecture review

## When to use
Use when someone designs, inherits or debugs an LLM agent or multi-agent system and wants to know whether the architecture will hold up: flaky behaviour, runaway cost, unclear responsibilities, hard-to-debug failures, or a "should this be multi-agent?" decision. For security questions use a dedicated threat-model skill as well.

## Collect first
Goal and success metric, who the users are, autonomy needed, current diagram or code summary, tools and what each can change, data sources, models, current failure examples, traffic and latency and cost targets.

## Procedure
### 1. Pin down the job
Write the task in one sentence, the success metric, the acceptable error rate and what a failure costs. If none exists, the first recommendation is to create them.

### 2. Check pattern fit (simplest that works wins)
Ladder: single model call -> fixed prompt chain -> router -> one agent with tools -> orchestrator with workers -> several collaborating agents. Move down the ladder only when evidence shows the simpler level fails. Multi-agent is justified by real needs: independent parallel subtasks, strict separation of permissions, or context that cannot fit one window. It is not justified by "roles feel natural".

### 3. Score twelve dimensions (0-3 each, evidence required)
Use `references/scorecard-template.md`. For each: what good looks like, what you observed, score, fix.
1. **Task decomposition:** clear responsibilities, independent subtasks, explicit inputs and outputs.
2. **Tool design:** one purpose per tool, verb names, typed parameters with enums, results size-limited and token-aware, errors that tell the model how to recover, idempotency keys for writes, dry-run for risky actions, no overlapping tools.
3. **State and memory:** one source of truth, what persists and why, expiry, no shared mutable scratchpad without ownership.
4. **Control flow and termination:** max steps, timeouts, retries with backoff, explicit done conditions, loop and repeat-call detection.
5. **Context management:** what enters the window and in what order, summarisation or retrieval policy, protection against oversized tool output.
6. **Reliability:** schema-validated structured outputs, repair-and-retry once, fallbacks, graceful partial failure, deterministic code for deterministic work.
7. **Human in the loop:** approval for irreversible actions, escalation path, clear handoff text.
8. **Observability:** trace per run with ids, every model and tool call logged with inputs, outputs, latency, tokens and cost; replay ability.
9. **Evaluation:** task-success tests, trajectory checks (right tools in a sensible order), regression suite, evaluation before every model or prompt change.
10. **Cost and latency:** budgets per run, caching, model routing, parallel calls, streaming.
11. **Security:** permission scoping, treatment of untrusted content, egress, secrets.
12. **Operations:** concurrency, rate limits, queues, versioning of prompts and tools, rollback, kill switch.

### 4. Failure-mode pass
For each tool and each model call ask: what if it times out, returns malformed output, returns nothing, returns too much, succeeds twice, or succeeds partially? What if the model repeats the same call, picks the wrong tool, or a model upgrade changes behaviour? List the answer and whether the design handles it (`references/failure-modes.md`).

### 5. Recommend
Top five risks ranked by likelihood x impact. A redesign proposal in text diagram form. A phased migration plan (quick wins within a week, structural changes next, long-term last). Metrics to prove each change worked.

## Output format
1. Verdict (2-3 lines). 2. Scorecard table. 3. Top five risks with evidence. 4. Proposed architecture (text diagram). 5. Migration plan with owners and metrics. 6. Open questions and assumptions.

## Anti-patterns to name when you see them
- An agent used for a fixed pipeline that code could run.
- One "god agent" with every tool and a huge prompt.
- Agents talking to each other in free text where structured messages would do.
- Unbounded loops or retries; no step or cost cap.
- Tools that dump whole files or tables into the context.
- Writes without idempotency keys, so a retry duplicates the action.
- Shared mutable memory that several agents overwrite.
- Success judged by reading a few transcripts instead of a test set.
- Hidden dependencies on one model's quirks with no regression tests.
- Prompts as the only safety control.

## Files in this skill

Reference files ship with the skill. Read one with the tool `load_skill_file`: `name` is `agent-architecture-review`, `path` is the file below.
- `references/failure-modes.md`
- `references/scorecard-template.md`
