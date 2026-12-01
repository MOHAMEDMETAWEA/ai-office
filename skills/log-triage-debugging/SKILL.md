---
name: log-triage-debugging
description: Debugs failures systematically with log triage: a script summarises logs into templates, bursts and new errors, then you reproduce, bisect, fix, add a regression test and write a short report.
version: 1
---
# Log triage and debugging

## When to use
Use when something fails and the evidence is logs, traces, error reports or user complaints: production errors, intermittent failures, slowdowns, flaky tests, "it worked yesterday". Also when a bug report is vague and needs structure.

## Procedure
### 1. Define the symptom precisely
Write: what was expected, what happened, when it started, who or what is affected, how often. If "it is slow" or "it fails sometimes", get numbers: which requests, how slow, what fraction.

### 2. Ask what changed
List changes near the start time: deploys, configuration, feature flags, dependency or runtime upgrades, data volume or shape, traffic pattern, infrastructure, certificates or credentials expiring, clock changes. Most incidents follow a change.

### 3. Triage the logs with the script
Call the tool `run_skill_script` with `script` set to `log_summarizer` and `input` set to the log text; add `--min-level WARN` to `args` to cut noise. It groups messages into templates (numbers, ids and addresses replaced), shows the most frequent errors, templates that appeared only late in the window, error bursts per minute and exception names. The tool runs this skill's own `scripts/log_summarizer.py` on the text you pass.
Read the output in this order: time window and timestamp coverage -> NEW templates -> first error burst -> top errors. The FIRST error in time is more likely the cause than the MOST FREQUENT one: later errors are often fallout.

### 4. Follow one failing request end to end
Pick a request or trace id from the top error and read everything with that id across services, in time order. Note the first abnormal line, the component that emitted it and what it was waiting for.

### 5. Form ranked hypotheses
Write 2-4 hypotheses, each with: what it predicts you will see, the cheapest check that could kill it, and its likelihood. Use `references/failure-signatures.md` to match patterns (timeouts, pool exhaustion, retry storms, memory leaks, clock skew, encoding, races, N+1 queries, bad deploys).

### 6. Test the cheapest discriminating check first
Prefer experiments that separate hypotheses: a query, a metric, a config diff, a replay of one request, a feature flag off, a canary. Change one thing at a time and write down the result.

### 7. Reproduce and shrink
Build the smallest input or environment that still fails. For regressions between two known versions, bisect the history (the version-control tool's bisect feature) with an automated pass/fail check. For flaky failures, loop the test and record the failure rate; fix only when you can make it fail on demand or explain the mechanism.

### 8. Fix and prove it
Fix the cause, not the symptom (a retry hiding a bug is a symptom fix). Add a regression test that fails before and passes after. Check neighbouring code for the same pattern. Confirm with the original metric that the symptom is gone.

### 9. Report
Use `references/debug-report-template.md`: impact, timeline, root cause, evidence, fix, prevention, and open questions. Keep facts apart from inference.

## Output format
Return: symptom statement; what the log summary showed (top three findings with counts and times); ranked hypotheses with the next check for each; if resolved, root cause with evidence, fix, regression test and prevention items.

## Pitfalls
- Chasing the most frequent message instead of the first abnormal event.
- Changing several things at once, then not knowing what fixed it.
- Declaring victory because the error stopped (it may be intermittent or hidden by a retry).
- Trusting log timestamps across machines without checking clock skew and time zones.
- Ignoring log gaps: missing logs are evidence too.
- Printing secrets or personal data into shared reports: redact first.
- Blaming the last person or change without evidence.

## Files in this skill

Reference files ship with the skill. Read one with the tool `load_skill_file`: `name` is `log-triage-debugging`, `path` is the file below.
- `references/debug-report-template.md`
- `references/failure-signatures.md`

Scripts ship with the skill and are run for you by the tool `run_skill_script`; you never execute them directly.
- `scripts/log_summarizer.py`
