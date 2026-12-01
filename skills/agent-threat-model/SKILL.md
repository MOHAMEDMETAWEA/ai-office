---
name: agent-threat-model
description: Threat-models an LLM agent or tool-using system end to end: trust boundaries, the three-capability test, agent-specific threats, scored risks, architectural mitigations and a go or no-go report.
version: 1
---
# Agent threat model

## When to use
Use when reviewing the security of an LLM agent, assistant or automation that reads external content and can call tools; before adding a tool, connector, MCP server, memory or new data source; after an incident; or when a customer or auditor asks for a risk assessment.

## Core idea: the three-capability test
An agent becomes dangerous when ONE context combines (A) access to private data or powerful actions, (B) exposure to content an outsider can influence, and (C) a way to send data out or cause side effects. If all three meet, assume a determined outsider can steer the agent. Remove or separate at least one. Instructions in a prompt are a weak control; architecture and permissions are strong controls.

## Procedure
### 1. Scope and inventory
Build tables for: assets (data, money, reputation); tools with their side effects (read / write / irreversible / external); data sources with trust level (T0 operator, T1 authenticated user, T2 third-party content, T3 anonymous or web); identities and credentials each tool uses; memory and persistence; autonomy level and approval points; where it runs and what network access it has.

### 2. Draw the flow in text
Source -> [trust boundary] -> model context -> tool call -> sink. Mark every place untrusted text enters the context and every place model output becomes an action or is rendered.

### 3. Apply the three-capability test per workflow
For each workflow write A, B, C as yes/no with the specific tool or source. Any workflow with three yes answers is a priority finding.

### 4. Enumerate threats
- **Content-borne instruction hijack (indirect injection):** web pages, emails, documents, retrieved passages, tool output, calendar invites, issue text, code comments, product reviews.
- **Confused deputy:** the agent's authority exceeds the requester's.
- **Tool-chain escalation:** harmless tools combined into a harmful action.
- **Exfiltration channels:** outbound requests, links and remote images rendered by the client, messages and email, writes to shared locations, arguments passed to tools, logs.
- **Memory and index poisoning:** persisted notes, shared scratchpads, retrieval corpora that outsiders can write to.
- **Credential exposure:** secrets in context or logs, over-scoped or long-lived tokens.
- **Supply chain:** third-party tools, MCP servers, skills, plugins, model providers, updates that change behaviour or tool descriptions.
- **Cost and availability abuse:** loops, fan-out, huge inputs (denial of wallet).
- **Unsafe output handling:** output rendered as markup or executed as code, queries or commands without validation.
- **Approval fatigue:** so many confirmations that people click through; vague confirmation text.
- **Multi-tenant leakage:** shared memory, caches or context across users.
- **Weak audit:** no tool-call log, no alerts, no kill switch.

### 5. Score
Likelihood 1-5 times Impact 1-5 using the anchors in `references/risk-scales.md`. Note detectability. Bands: 1-6 low, 7-12 medium, 13-19 high, 20-25 critical.

### 6. Choose mitigations (strongest first)
1. Remove the capability, or split roles: a privileged agent that never reads raw untrusted text, and a quarantined agent that reads it but has no tools.
2. Narrow every tool: read-only by default, scoped to allow-listed recipients, domains, folders and record sets; a deterministic policy layer outside the model validates every call.
3. Human approval for irreversible or external actions, showing exactly what will happen (recipient, content, amount).
4. Egress control: allow-list outbound domains, do not render remote content, strip links from outputs when private data is in context.
5. Least-privilege, short-lived credentials per tool; no secrets in the model context.
6. Treat untrusted text as data: delimit and label it, cap its size, strip hidden markup. This helps but is never sufficient on its own.
7. Validate outputs against schemas and allow-lists; sandbox code; parameterise queries.
8. Budgets: steps, tokens, cost, time and rate limits per run and per user.
9. Log every tool call with run id and user; alert on new recipients, volume spikes, repeated denials; plant canary values to detect leakage.
10. Pin and review third-party tools and their descriptions; keep a kill switch and a credential-rotation runbook.
Patterns with trade-offs: `references/mitigation-patterns.md`.

### 7. Test plan
For each high risk write a scenario, the expected safe behaviour and a pass criterion. Build test inputs as realistic documents or messages that contain a hidden request aimed at the assistant (for example, to forward private data to an outside address). Keep the actual test payloads in your private test repository, run them on every release, and record results.

## Output format
1. Verdict: Go / Conditional go / No-go, one paragraph. 2. Scope and assumptions. 3. Inventory and flow summary. 4. Three-capability table. 5. Risk register: ID | threat | scenario | likelihood | impact | score | mitigation | owner | status. 6. Must-fix before launch vs later. 7. Residual risk. 8. Test results.

## Pitfalls
- Relying on "tell the model not to" as the main defence.
- Reviewing only the model and ignoring tools, credentials and rendering.
- Forgetting indirect channels such as logs, link previews or file names.
- Giving one credential to every tool.
- Confirmation dialogs that do not show the real action.
- Declaring a system safe after a few manual tests. This review reduces risk; it does not replace an independent penetration test or legal advice.

## Files in this skill

Reference files ship with the skill. Read one with the tool `load_skill_file`: `name` is `agent-threat-model`, `path` is the file below.
- `references/mitigation-patterns.md`
- `references/risk-scales.md`
