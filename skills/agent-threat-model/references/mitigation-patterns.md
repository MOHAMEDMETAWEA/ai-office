# Mitigation patterns

| Pattern | Idea | Use when | Trade-off |
|---|---|---|---|
| Quarantine split | A reader agent sees untrusted text and has no tools; a privileged agent gets only validated, structured fields from it | content from outsiders must influence actions | extra latency, design effort |
| Action allow-list | The model proposes; code checks the action against a fixed list and parameter rules | actions are enumerable | less flexible |
| Scoped tools | One tool per narrow job, bound to specific folders, recipients, tables | any write or external tool | more tools to maintain |
| Approval with diff | Human sees the exact change (to whom, what, how much) and approves once | irreversible or external actions | approval fatigue if overused: batch and risk-tier |
| Egress allow-list | Only named domains reachable; no remote rendering | private data in context | breaks open-web browsing |
| Canary values | Unique fake secrets in data and prompts; alert if they ever appear outbound | detection of leaks | detection, not prevention |
| Short-lived credentials | Tokens minted per run with minimal scope | any tool with auth | needs a token service |
| Budget limits | Caps on steps, tokens, spend, time | loops and abuse | may cut off legitimate long tasks |
| Read-only first | Start every tool in read-only mode; enable writes per use case | new deployments | slower rollout |
| Dry-run mode | Tool returns what it WOULD do for review | risky automations | extra step |

## Designing good approvals
Show who/what/where in plain words, highlight anything outside the user's request, default to deny, and never bundle several unrelated actions in one approval.
