# AI Engineer Toolkit: eight engineering skills inside AI Office

This is the reference page for the eight skills added in v1.7. It is written for someone who did not build them: what each skill does, what it explicitly does not do, and the exact call that invokes it.

The eight skills were supplied as a pack ("AI Engineer Toolkit") with a `SKILL.md` per skill, a `references/` folder of checklists and templates, and six small Python scripts. They are now part of the office's skill library: employees load them like any other skill, and the scripts run through a tool instead of a shell. The text of each skill was kept as supplied apart from the changes listed under "What was adapted" below, so the promises are the author's, not rewritten to fit.

## The eight skills at a glance

| Skill | What it does | What it does not do | Invoked with |
|---|---|---|---|
| `rag-eval-designer` | Designs a retrieval evaluation: golden set, retrieval metrics with confidence intervals, groundedness checks, stage-by-stage failure diagnosis, regression gates. | Does not build your dataset, call your retriever, or judge answers for you; the script scores ids you export. | `run_skill_script` (`rag_metrics`) |
| `eval-driven-prompt-iteration` | A measured loop for prompts and model changes: eval set, scoring, one change at a time, paired statistics, regression suite. | Does not write the better prompt and does not replace human review of the final call. | `run_skill_script` (`paired_compare`) |
| `agent-architecture-review` | A scored review of an agent design across twelve dimensions, plus failure modes, a redesign sketch and a migration plan. | Does not read or run your code, does not load test, does not replace a security audit. | `load_skill` + `load_skill_file` |
| `agent-threat-model` | A structured security review for tool-using agents: three-capability test, risk register, mitigations, go/no-go verdict. | Does not replace a penetration test or legal advice, and contains no working attack payloads. | `load_skill` + `load_skill_file` |
| `llm-cost-optimizer` | Finds where LLM spend goes and models each saving lever, including fine-tuning break-even, with your own prices. | Has no prices built in and does not measure your cache hit rate or your quality. | `run_skill_script` (`cost_model`) |
| `dataset-quality-audit` | Profiles a CSV and audits it for leakage, duplicates, labels, splits and PII, ending in a fix list and a readiness verdict. | Does not prove values are true, does not check train/test overlap, does not clean or transform data. | `run_skill_script` (`profile_csv`) |
| `log-triage-debugging` | Turns raw logs into templates, bursts and new-in-window signals, then drives ranked hypotheses and a regression test. | Does not reach your servers, does not fix code, does not know what changed in your deployment. | `run_skill_script` (`log_summarizer`) |
| `skill-publish-readiness` | A pre-publish checklist and structural linter for a skill or a pack, plus listing copy and a test plan. | Structure only: it does not prove a skill triggers well, and does not guarantee marketplace approval. | `lint_skill` |

Each skill is assigned to the roles that can use it, and only those roles can load it or call its tools:

| Role | Skills from this pack |
|---|---|
| General Manager | `llm-cost-optimizer` |
| AI Researcher | `rag-eval-designer`, `eval-driven-prompt-iteration`, `dataset-quality-audit`, `log-triage-debugging` |
| Product Manager | `agent-architecture-review`, `agent-threat-model` |
| Ads Reviewer | `dataset-quality-audit`, `eval-driven-prompt-iteration` |
| Skills Lead | `skill-publish-readiness` |

## The six scripts

A language model approximates arithmetic. These scripts do not, and that is the point: metrics, paired statistics, cost arithmetic, CSV profiling and log grouping are all cases where a plausible-sounding number is worse than no number.

| Script | Skill | Input | Report |
|---|---|---|---|
| `rag_metrics.py` | rag-eval-designer | JSON lines: `{"query_id", "relevant", "retrieved", "gains"}` | MRR, MAP, hit/recall/precision/nDCG at each k, bootstrap intervals, miss rate, worst queries |
| `paired_compare.py` | eval-driven-prompt-iteration | `--a` / `--b` score lists, or JSON lines with `a` and `b` | mean difference with a bootstrap interval, sign-flip permutation test, wins/losses/ties, Cohen's dz, exact McNemar for pass/fail |
| `cost_model.py` | llm-cost-optimizer | a JSON config (or nothing, for an illustrative sample) | baseline monthly cost, each lever alone, all levers together, fine-tuning payback |
| `profile_csv.py` | dataset-quality-audit | CSV text, optional `--target` | per-column profile plus severity-ranked findings: ragged rows, duplicates, missing, outliers, mixed types, PII, leakage, imbalance |
| `log_summarizer.py` | log-triage-debugging | log text, optional `--min-level` | time window, top templates, top errors, new-in-window templates, error bursts per bucket, exception names |
| `skill_lint.py` | skill-publish-readiness | a skill folder, via `lint_skill` | errors, warnings, score, and the specific structural problems |

### How a script is run

An employee calls the tool `run_skill_script` with three fields: `script` (one of the five data scripts), `input` (the data as text) and optional `args` (flags with their values). For example:

```json
{"script": "profile_csv", "input": "id,price,label\n1,10,yes\n2,-5,no\n", "args": ["--target", "label"]}
```

What the tool does with that:

1. Checks the script name against a fixed allow-list. Unknown names are refused.
2. Checks every flag against that script's own list, and checks the value's shape (a column name, a level, a list of numbers, a whole number). No free-form command line.
3. Writes `input` to a temporary file and passes that file as the script's argument. There is no shell, so quoting cannot break out.
4. Runs the script with a minimal environment: `PATH`, `HOME` (the temp folder), `LC_ALL`, `PYTHONIOENCODING`, `PYTHONDONTWRITEBYTECODE`. The office's API keys and settings are not passed to the child process.
5. Stops it after 20 seconds and caps the returned report at 8,000 characters.

The scripts are read from the repository's `skills/<skill>/scripts/` folder, never from the office's own skills folder. A skill that an agent proposes, or that you add from the Skills tab, is text only: it can never become executable code. The scripts themselves use the standard library only, open only the file they are given, and make no network calls.

`skill_lint.py` is different: it needs a folder, so it has its own tool, `lint_skill`, which takes a skill name from the bundled library (or `all`) and returns the linter's report. A whole-library run returns a table of issues per skill instead of thousands of lines, because the tool result is capped.

## Each skill in detail

### rag-eval-designer

**What it does.** Builds the evaluation side of a retrieval-augmented system: success targets and failure modes, a golden set with answerable and unanswerable questions, retrieval metrics with intervals at the k you actually feed the generator, generation checks including groundedness and refusal correctness, a diagnosis table that maps a symptom to its likely cause and the cheapest experiment, and a regression gate for CI.

**What it does not do.** It does not create your golden set, it does not call your retriever, and it does not judge answers unless you calibrate a judge first (the skill explains the calibration protocol). The script scores retrieval from ids you export; it never sees your documents or your answers, so it cannot tell you whether an answer was right.

**How it is invoked.** Load the skill, export one JSON line per query, then:

```json
{"script": "rag_metrics", "input": "{\"query_id\":\"q1\",\"relevant\":[\"d1\",\"d4\"],\"retrieved\":[\"d4\",\"d9\",\"d1\"]}", "args": ["--k", "1,3,5,10"]}
```

Reference notes (`references/golden-set-guide.md`, `references/judge-protocol.md`) are read with `load_skill_file`.

### eval-driven-prompt-iteration

**What it does.** Turns "this prompt feels better" into a decision: a task spec with binary requirements, an eval set with slices and a frozen holdout, scoring from cheapest reliable to human review, a one-change-at-a-time loop, paired statistics, a decision rule, failure reading, overfitting guards and a regression suite. It also covers model migrations.

**What it does not do.** It does not write the better prompt, and it does not make the shipping decision: the skill is explicit that human review decides. `paired_compare.py` reports what the numbers say about the examples you gave it; it cannot tell you whether those examples are representative.

**How it is invoked.** Either pass the two score lists, or pass JSON lines:

```json
{"script": "paired_compare", "args": ["--a", "1,0,1,1,0", "--b", "1,1,1,1,0"]}
```

Add `--lower-is-better` for cost or latency. With fewer than 20 examples the script says so instead of pretending the difference is real.

### agent-architecture-review

**What it does.** Scores an agent design on twelve dimensions (task decomposition, tool design, state, control flow, reliability, human in the loop, observability, evaluation, cost, security, operations), runs a failure-mode pass over every tool and model call, ranks the top five risks, sketches a simpler design and gives a phased migration plan. It opens with the "simplest that works wins" ladder, so a fixed pipeline that code could run is named as an anti-pattern.

**What it does not do.** It does not read or execute your code and it does not load test anything: it works from the description you give it, so its verdict is only as good as that description. It does not replace a security review; the skill says so and points at a threat model instead.

**How it is invoked.** `load_skill {"name": "agent-architecture-review"}`, then `load_skill_file` for `references/scorecard-template.md` (the twelve-dimension table) and `references/failure-modes.md`. There is no script; the output is the written review in the format the skill specifies.

### agent-threat-model

**What it does.** Threat-models an agent that reads external content and calls tools. Its core test is the three-capability check: private data or powerful actions, exposure to content an outsider can influence, and a way to send data out. If one context has all three, the design is assumed steerable. The skill then inventories assets, tools, data sources and credentials, draws the flow with trust boundaries, enumerates agent-specific threats (indirect injection, confused deputy, tool-chain escalation, exfiltration, memory poisoning, credential exposure, supply chain, denial of wallet, unsafe output, approval fatigue, multi-tenant leakage, weak audit), scores risks, orders mitigations from strongest (remove the capability, split roles) to weakest (tell the model not to), and ends with a go / conditional go / no-go verdict.

**What it does not do.** It is not a penetration test and not legal advice. It contains no attack payloads: it describes categories and goals, and tells you to keep real test payloads in a private repository. It also cannot check that a mitigation is actually implemented; it reviews the design.

**How it is invoked.** `load_skill {"name": "agent-threat-model"}`, then `load_skill_file` for `references/risk-scales.md` (likelihood and impact anchors) and `references/mitigation-patterns.md`.

### llm-cost-optimizer

**What it does.** Measures before cutting: per-request logging (input tokens by component, output tokens, latency, cache hits, retries), cost per request, feature and user, the top three drivers, then a ranked list of levers with their risks: fix waste, prompt caching, trim input, control output, route by difficulty, batch, cache results, specialise. It protects quality with a paired comparison before and after each lever, a staged rollout with rollback, and a latency section that tracks p50 and p95 rather than averages. Governance covers budgets and alerts.

**What it does not do.** It knows no prices. `cost_model.py` is pure arithmetic on the config you supply, and the sample config is labelled as illustrative. It does not measure your cache hit rate, and it does not tell you whether a cheaper model is good enough: that is your eval set's job. It also warns that lever savings interact and must not be added up naively.

**How it is invoked.** First `{"script": "cost_model"}` with no input, to get the example config. Replace every illustrative number, then:

```json
{"script": "cost_model", "input": "{\"requests_per_month\":100000,\"avg_input_tokens\":1000,\"avg_output_tokens\":200,\"price_in_per_mtok\":2.0,\"price_out_per_mtok\":8.0}"}
```

### dataset-quality-audit

**What it does.** Profiles a CSV and judges the findings along nine dimensions: provenance, completeness, validity, uniqueness, consistency, timeliness and drift, label quality, leakage and split sanity, privacy and fairness. The script reports row and column counts, ragged rows, duplicate rows, per-column type and missing rate, numeric summaries with outliers, mixed types, padded or case-inconsistent categories, impossible negatives, email and phone-like values, constant and ID-like columns, and, with a target, class imbalance and possible leakage. The skill then tells you to verify high findings by hand on ten raw rows, decide an action per finding (fix at source, clean with a documented rule, keep and flag, exclude), and recommend a split strategy.

**What it does not do.** It does not prove that values are true, only that they are well formed. It does not check overlap between separate train and test files, does not check time-based leakage, and does not transform or clean data: it audits. It flags PII patterns, which is a hint to look, not a compliance verdict.

**How it is invoked.** The CSV goes in as text:

```json
{"script": "profile_csv", "input": "id,price,label\n1,10,yes\n2,-5,no\n", "args": ["--target", "label"]}
```

Add `--max-rows` for a very large file and say that the profile covers a prefix.

### log-triage-debugging

**What it does.** Defines the symptom, asks what changed, and groups the logs into templates: most frequent templates, top errors, templates that appear only late in the window, error bursts per minute and exception names. It then drives a disciplined debugging loop: follow one request end to end, form ranked hypotheses with the cheapest discriminating check, reproduce and shrink, bisect regressions, fix the cause rather than the symptom, add a regression test, and write the report with facts separated from inference. Its strongest instruction is that the first error in time is more likely the cause than the most frequent one.

**What it does not do.** It does not reach your servers, read your traces or fix code, and it does not know what you deployed. It works on the log text you pass it. Timestamps from different machines are only as good as their clocks.

**How it is invoked.** Paste the log lines as `input`:

```json
{"script": "log_summarizer", "input": "2026-12-01T10:00:02Z ERROR DatabaseTimeout: could not connect to db-1 after 30s", "args": ["--min-level", "WARN"]}
```

### skill-publish-readiness

**What it does.** A pre-publish review for a skill or a pack: define the one job and the buyer, write the description first (it is the only text an agent always sees, so it decides when the skill loads), frontmatter, body structure with checkable steps and an output format, scripts that stay standalone and safe, content that trips security review, a test protocol of prompts that should and should not trigger the skill, listing copy, pricing and packaging thoughts, ownership and maintenance.

**What it does not do.** `skill_lint.py` checks structure: frontmatter, description length, required sections, referenced files, banned file types, script hygiene. It cannot tell whether a skill triggers well, whether its advice is any good, or whether a marketplace will approve it. Only real runs in real agents and the marketplace's own review answer those, and the skill says so.

**How it is invoked.** `lint_skill {"name": "rag-eval-designer"}` for one skill, `lint_skill {"name": "all"}` for the whole library. Reference notes: `references/listing-copy-template.md`, `references/test-prompts-template.md`.

## What was adapted for this project

The pack assumes an agent that can run files from a skill folder. AI Office does not give agents a shell, so four things changed:

1. **Script calls became tool calls.** Every sentence of the form "run `scripts/x.py`" now names `run_skill_script` with the script, the input and the flags. The scripts themselves were not edited.
2. **Reference notes became readable.** Several skills point at `references/*.md`. The skill loader now lists and serves those files, and `load_skill_file` reads one for an employee who has the skill. Without this the skills would cite files nobody could open.
3. **Frontmatter follows this repo.** `version: 1` as an integer (the upgrade mechanism compares integers), and two descriptions were shortened to fit the 200-character limit the loader enforces: `dataset-quality-audit` and `llm-cost-optimizer`. Their meaning is unchanged.
4. **`skill_lint.py` got its own tool.** It takes a folder, not text, so `lint_skill` runs it over the bundled library and returns a per-skill table for a whole-library run.

Nothing was removed from any skill.

## Trigger testing: does a description actually get the skill loaded?

A skill only helps if the agent loads it, and an agent chooses by the one-line description. So the descriptions were tested against prompts, using the pack's own protocol: 10 prompts that should load each skill, 10 that should not, 5 vague ones. The set is in `office/trigger_prompts.json`, 200 prompts in total. Forty of them (five per skill) came with the pack's listing document; the other 160 were written for this project to reach the protocol, and each prompt records which it is.

Run it with `python -m office.triggers --method model`. One model call per skill: the model sees that skill's real description and its 25 prompts and answers with the numbers of the requests that should load it. Eight calls in total, on the same free model the app uses. `--method lexical` is a deterministic word-overlap check that needs no model; it scores 39/80 here, which is why it is used as a vocabulary diagnostic and not as the trigger measure.

Results before and after the one description change:

| Skill | Should trigger | Wrongly triggered | Vague picked |
|---|---|---|---|
| rag-eval-designer | 10/10 | 0/10 | 5/5 |
| eval-driven-prompt-iteration | 10/10 | 0/10 | 4/5 |
| agent-architecture-review | 10/10 | 0/10 | 5/5 |
| agent-threat-model | 10/10 | 0/10 | 3/5 |
| llm-cost-optimizer | 10/10 | 0/10 | 5/5 |
| dataset-quality-audit | 10/10 | 0/10 | 5/5 |
| log-triage-debugging | 9/10 -> 10/10 | 0/10 | 5/5 |
| skill-publish-readiness | 10/10 | 0/10 | 3/5 |
| **Total** | **79/80 -> 80/80** | **0/80** | **35/40** |

**The one change.** `log-triage-debugging` missed "Write an incident report from these notes", a use case the pack's own listing claims and its own step 9 covers, because its description said "write a short report" and never said "incident". The description now ends "write a short incident report". Nothing else changed; no other skill missed a prompt or took one it should not.

**What this shows.** Every description covers the requests it claims, and none of them grabbed an adjacent request from the negative set, which is the harder half: "Write a RAG chatbot in Python" did not load the RAG evaluation skill, "Clean my data with pandas" did not load the dataset audit, "Set up logging in my app" did not load log triage. Vague prompts loaded the skill 35 times out of 40, which is the right behaviour for a vague request inside the skill's own domain: a loaded skill can ask a clarifying question, an unloaded one cannot.

**What it does not show.** This is not a live agent choosing among 39 skills. Each call isolates one description, so a model that also sees every other skill has more chances to pick a neighbour instead; a real agent run would be the stronger test. The positive prompts were written by the same person who wrote the descriptions, so they lean towards the descriptions' vocabulary; the negative set is deliberately adjacent (write the thing vs evaluate the thing, clean the data vs audit it) and is the part that carries signal. And a model loading a skill says nothing about whether it then follows the procedure.

## What was verified, and what was not

Verified here, by the project's own test run (`tests/test_v17.py` and `tests/test_v17_triggers.py`, 34 tests, part of the 158-test suite):

- All eight skills install through the normal loader with descriptions the loader can keep whole, and are assigned to roles that can load them.
- Every one of the eight passes the pack's own linter with **0 errors and 0 warnings**.
- The scripts produce the numbers computed by hand for the fixtures: recall@1 0.250, nDCG@3 0.710, MRR 0.667 for the three-query retrieval fixture; a +0.2000 mean difference with an exact McNemar p of 1.0000 on the five-example paired fixture; a $396.00 baseline, $286.00 after trimming input, $297.00 with caching, $87.00 with fine-tuning and a 3.2-month payback on the cost fixture; the expected leakage, PII, negative-value and duplicate findings on the CSV fixture; three grouped `DatabaseTimeout` errors in one burst bucket on the log fixture.
- Bad requests are refused: unknown script, missing input, a flag that is not on that script's list, a column name containing a path, an out-of-range level, input over the size limit.
- The child process gets a minimal environment, so API keys are not passed to a script.
- Only scripts shipped with the app can run: a script dropped into the office's skills folder is refused.
- An employee without the grant is blocked from `run_skill_script` at the permission layer, and `load_skill_file` refuses a skill that is not assigned.
- Every description is under the loader's 200-character limit, the prompt set is complete (10 / 10 / 5 per skill, no prompt reused), and the trigger run is reproducible with `python -m office.triggers`.

Not verified, and worth saying out loud:

- **The pack shipped with no test suite at all.** Neither archive contains a test file, a test runner or a fixture, so there was nothing in it to run against its own numbers. Every number above comes from `tests/test_v17.py` and `tests/test_v17_triggers.py`, written for this project: 34 tests, with expectations computed by hand. They are ours, not the pack's.
- **Whether a model follows a skill once it is loaded.** Trigger testing (the section above) covers selection only. No recorded run shows a model obeying one of these procedures end to end.
- **Marketplace rules, prices and listing status.** Not checked here.
- **The scripts' behaviour on real data at scale.** They were tested on small fixtures; `profile_csv.py` on a 1M-row export and `log_summarizer.py` on a multi-GB log are untested.
