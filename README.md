# AI Office — a team of persistent AI employees with a live virtual office

[![tests](https://github.com/MOHAMEDMETAWEA/ai-office/actions/workflows/tests.yml/badge.svg)](https://github.com/MOHAMEDMETAWEA/ai-office/actions/workflows/tests.yml)

You are the CEO. Give a goal to the **General Manager**; he plans tasks, employees work in parallel with their own
Job Description / skills / tools, he reviews and reports back. Everything is visualised live in a virtual office
(isometric view + floor plan) that you can open from your phone.

**Zero third-party runtime dependencies** (Python 3.11+ stdlib only). Talks to the Anthropic Messages API over HTTPS.

## Live demo and video
- **Live demo:** https://ai-office-zi0k.onrender.com (free hosting: the first load after idle can take about a minute). Whether that instance is on a real model or on the scripted mock is reported by the service itself, in the header badge and at /verified. This file does not assert it.
- **Demo video (2m25s, real screen capture of the deployed demo):**

https://github.com/user-attachments/assets/36202c8f-6474-4c68-9bd5-55a803915bb6

<img width="1280" height="900" alt="Team tab: company profile and role catalog" src="https://github.com/user-attachments/assets/ea9e5c43-9e20-4337-82ad-e89daeba78f0" />
<img width="1280" height="900" alt="Approvals inbox" src="https://github.com/user-attachments/assets/7cc7ea24-1e3e-40bf-9159-758f9e4ab01a" />
<img width="1280" height="900" alt="Stats tab with goals done and waiting for you" src="https://github.com/user-attachments/assets/49ac9b4d-79d0-441b-8235-e16530fba0c3" />
<img width="1280" height="900" alt="Team tab in Arabic (RTL)" src="https://github.com/user-attachments/assets/7da96e65-91d1-4f94-af5f-097cd4811fb3" />
<img width="390" height="844" alt="Phone layout in Arabic" src="https://github.com/user-attachments/assets/29be4871-de5f-427b-9718-0acee73b5165" />

## Changelog (latest)
- **Role catalog:** 10 ready roles (for example Sales Representative, Customer Service, Accountant). Hiring a role only creates an approval request; nothing joins the team until you approve. New Team tab, `/api/catalog` and `/api/catalog/hire`.
- **Company onboarding:** owner (taken from the signed-in account, editable), company name and business type, plus a suggested starter team. The suggestion only files hire requests for you to approve. `/api/company` and `/api/company/team`.
- **Arabic / RTL:** a toggle that switches the interface labels, roles and catalog descriptions to Arabic and flips the layout. Text written by the AI employees, employee names and canvas labels are not translated.
- **Phone layout fix:** the header and tab bar no longer overflow at 390 px in English or Arabic.
- **Stats:** two new KPIs, "goals done" and "waiting for you".
- **Not built:** a candidates pipeline and revenue counters. There is no real data behind them, so the UI does not show them.

## What you see in the UI
- **Office view** (isometric) and **floor plan**: employees sit at desks, walk to each other to hand over tasks, gather in the meeting room, and show typing dots and a "Working on..." bubble while they work. A live ticker and an activity feed narrate what is happening.
- **Task board** (Backlog / In progress / Done / Blocked). Click any card to open the **deliverable** as a formatted document (headings, lists, tables), with the brief, the tool activity, quality checks, time and token use. Copy it or download it as Markdown.
- **Goals** show a progress bar and the General Manager's report. **Download all (.md)** exports the report and every deliverable in one file.
- **Chat** with any employee (profile card shows job description, skills and tools), **Meeting**, **Approvals**, **Stats** (KPIs, per-employee usage) and a light/dark theme switch.
- Demo goals to try: "Launch a campaign for a new coffee brand" (research, product brief, headlines, storyboard), "Hire a social media manager" (HR drafts a job description and you approve it), "Prepare my morning brief" (assistant plus priorities).
- On an instance running the mock, deliverables are role-specific and labelled as offline demo output: illustrative, not real research.

## Run
```bash
# offline demo (no API key, deterministic mock employees)
LLM_PROVIDER=mock MOCK_DELAY=0.5 python -m office.server        # open http://127.0.0.1:8000

# real Claude
export ANTHROPIC_API_KEY=sk-ant-...   LLM_MODEL=<current model name from Anthropic docs>
python -m office.server
```
Other entry points: `python -m office.cli "your goal" --mock` · tests: `python -m unittest discover -s tests -t .`
(UI tests need `pip install playwright` + a Chromium install; backend/server tests need nothing).
As of the role catalog release the suite has 195 tests: 161 backend, API, OpenRouter-client and trigger tests, plus 34 headless-browser UI tests (counted from full runs on 2026-12-05; all passed).

Phone access: set `OFFICE_HOST=0.0.0.0` **and** `OFFICE_TOKEN=<long random>` and put it behind HTTPS (e.g. a reverse proxy / tunnel);
open `https://host/?token=<token>`. Without a token keep the default `127.0.0.1`.

## Skills library (43 bundled skills as of v1.8)
Skills are folders with a `SKILL.md` (name, description, steps, output format, rules) that employees load on demand. The Skills tab in the UI lists them, shows who uses each one and lets you download any of them.
`goal-decomposition`, `calendar-scheduling`, `deliverable-qa`, `untrusted-content-handling`, `executive-briefing`, `research-digest`, `competitor-analysis`, `source-verification`, `prd-writing`, `okr-planning`, `meeting-minutes`, `copywriting-style`, `social-post-calendar`, `email-sequence`, `ad-review`, `ab-test-plan`, `storyboard`, `video-script-shortform`, `inbox-triage`, `job-description-writing`, `skill-authoring`. The 10 skills added in v1.5 are listed under "v1.5 additions" below.
Each skill states its limits (for example: no invented sources, drafts only, nothing sent without approval). New skills proposed by the Skills Lead still need your approval.

The eight skills added in v1.7 come with reference notes and six small Python scripts that do exact arithmetic (retrieval metrics, paired statistics, a cost model, a CSV profiler, a log summariser, a skill linter). Employees call them through the `run_skill_script` tool, which only runs scripts that ship with the app, with a fixed flag list, a temporary input file, a minimal environment and a timeout. Full page: [docs/ai-engineer-toolkit.md](docs/ai-engineer-toolkit.md).

## Revising work
Open any finished task card and use **Ask for changes**: the owner revises the previous version using your feedback (one extra model call). A blocked task has a **Retry task** button. API: `POST /api/tasks/<id>/revise {"feedback": "..."}` and `POST /api/tasks/<id>/retry`.

## Proof, not claims (the evidence rule)
A task is done only when its owner can open the file the employee actually wrote. Every employee has `write_file`, and the brief it is given says so. A task that ends without one keeps its text, moves to its own **Finished, no proof** column and is marked unproven instead of done; the card shows a **proof** chip that opens the file (`GET /api/artefacts/<task>/<name>`, served only to its own office).

There is no exception for approval-only tasks. The artefact of an approval request is the request document itself: what is being asked, what it costs, what happens on approval, and what happens if it is refused. An employee that wants your signature and cannot show you the page you are signing is not ready to ask. A rule with a hole in it gets used as the hole.

## Run with Docker (one command)
```bash
docker compose up --build        # then open http://localhost:8000
```
Default is the offline **mock mode**: no key, no cost. For real free models, copy `.env.example` to `.env`, set `LLM_PROVIDER=openrouter` and `OPENROUTER_API_KEY=...`, and run the same command. `.env` is git-ignored and excluded from the image, and the port is bound to localhost only. The Docker files were written without a Docker daemon in the build sandbox; CI runs the tests, but the same Dockerfile is what builds the online demo on Render, so the image build is verified there.

## Online demo
**Try it live: https://ai-office-zi0k.onrender.com** (free Render instance, built from this repo's Dockerfile). The mode is a property of the deployment, not of this repository: the service reports it at `/api/health` and `/api/state`, the header badge shows it, and /verified states it in words on load. It has run both ways - scripted mock with no key, and a real free model - so read the badge rather than assume. The free instance sleeps when idle, so the first load can take about 50 seconds. A real-model transcript is kept in `docs/real-run-sample.md`.

## No Claude API key? Use OpenRouter (free models)
```bash
# 1) create a key at https://openrouter.ai/keys   2) then:
export LLM_PROVIDER=openrouter OPENROUTER_API_KEY=sk-or-...        # LLM_MODEL defaults to auto-free
# or put the same two lines in a .env file next to where you run the server (loaded automatically, git-ignored)
python -m office.models      # lists CURRENTLY free models that advertise tool support (no key needed)
python -m office.doctor      # real check: reply, tool-use, full mini-goal
python -m office.server
```
- **Free-tier limits (OpenRouter docs): 50 requests/day, 20/minute; failed attempts count too; 1000/day once you have bought $10 of credits.**
  One goal costs roughly 10-15 requests and a meeting about as many, so ~3-4 goals per day. The UI shows an approximate counter.
  The app throttles itself to 18 requests/minute for free models. **Rehearse with `LLM_PROVIDER=mock` and keep the real quota for the demo.**
- `auto-free` picks a free tool-capable model and falls back to the next if one is unavailable. An explicit `LLM_MODEL` is never swapped silently.
- Free models are weaker: tool calling may be unreliable on some. `doctor` tells you; if it fails, pick another id from `python -m office.models`.
- Tasks run in waves (researcher, then makers, then reviewers) and later waves see earlier output, so reviewers review real work.
- **No live web search in this mode**: the Researcher is told to label findings as unverified model knowledge and not invent URLs.
- Any other OpenAI-compatible endpoint: `LLM_PROVIDER=openai_compat OPENAI_BASE_URL=... OPENAI_API_KEY=... LLM_MODEL=...` (not tested against real services).
- Anthropic's API is billed separately from a claude.ai subscription (check console.anthropic.com); it remains supported with `LLM_PROVIDER=anthropic`.

## Before the demo (5 minutes)
1. Set your provider key (see above) then **`python -m office.doctor`**. It checks, against the real API: key + model name,
   tool-use round trip, web search, and a full mini-goal. If web search fails set `WEB_SEARCH=0`.
2. Start `python -m office.server`, run one goal from the Goal tab, open Tasks / Stats, approve a hire, start a meeting.
3. No internet or key on the demo machine? `LLM_PROVIDER=mock python -m office.server` replays the same flows with scripted employees (clearly labelled “[mock]”).
   Say so when presenting: do not pass mock output off as model output.

## What is implemented (all milestones of spec v2)
| # | Feature | Where |
|---|---|---|
| 1 | Employees, tasks, bounded agent loop, audit log, token/step budgets, tool allow-lists | `agents.py`, `tools.py`, `db.py` |
| 2 | Skills (`skills/<name>/SKILL.md`, loaded on demand), HR hiring flow with CEO approval, JD updates, skill proposals | `skills.py`, `approvals.py` |
| 3 | GM planning + task tracking + review/report; interval scheduler (daily digest, morning brief; disabled until you enable) | `orchestrator.py`, `scheduler.py` |
| 4 | Live events (SSE) -> office UI: avatars walk, work, talk; new hires walk in; bubbles; task board | `events.py`, `server.py`, `web/index.html` |
| 5 | Direct chat with any employee (persistent history + memory notes); multi-agent meetings in the meeting room with transcript, summary, auto-created tasks | `agents.chat`, `meetings.py` |
| 6 | Executive Assistant: calendar + email via **local JSON providers**, draft-only replies, send / calendar writes need approval | `providers.py`, `tools.py` |
| 7 | Quality checks per task, token + cost metrics, approvals inbox, audit trail | `evals.py`, Stats tab |

## Security model
- Least privilege: an employee can only call tools in its own list; denied calls are logged.
- Side effects (hire, JD change, new skill, send email, calendar write) are only *requested* by agents; **only your Approve click executes them**.
- Email replies can only go to the original sender (no arbitrary recipients). Email/web content is wrapped as untrusted data and the system prompt forbids following it.
- Hiring can only grant a fixed safe tool set; privileged tools (create_task, hiring, etc.) are not grantable.
- Optional bearer token on every `/api` call; request size limit; all UI output HTML-escaped (tested against an injected `<img onerror>`).
- Skill scripts are not user content: `run_skill_script` runs only the six allow-listed scripts under `skills/<skill>/scripts/` in the repository, never a file from the office's skills folder, and passes them a minimal environment (no API keys).

## Verified here vs NOT verified (read this)
Verified by the automated tests (backend, HTTP API, OpenRouter client, headless-browser UI) (stable across repeated runs): full goal flow, hiring/skills/JD/memory, approvals (incl. double-approve and
conflict handling), assistant tools, prompt-injection containment at the permission layer, chat history, meetings, scheduler, metrics,
HTTP API + SSE + auth + validation, **LLM HTTP client against a local fake of the Anthropic API** (headers, tool round-trip, 429 retry,
`pause_turn`, errors), and the UI in headless Chromium (avatars walk, new hire appears, approval badge, chat, meeting gathering, zoom/pan,
no console errors, XSS-safe) with screenshots reviewed.

**NOT verified — you must check these on your side:**
0. **Real OpenRouter calls: tested live on 2026-11-30.** `python -m office.doctor` passed (plain reply, tool round-trip, mini goal) and full goals, chat and a meeting ran on free models via `LLM_MODEL=auto-free` (see `docs/real-run-sample.md` for a real output). It is one day of testing on one free account: free-model availability, speed (a goal takes a few minutes) and tool-calling quality change over time, and the 50 requests/day free cap allows only about 3 goals a day. The Anthropic path and other OpenAI-compatible services were never run live.
1. **Real Anthropic calls** (run `python -m office.doctor` to check them in seconds). The sandbox had no internet. Confirm: model name in `LLM_MODEL`, the web-search server tool type
   `web_search_20250305` (in `tools.py`), and that a long web-search run resumes correctly via `pause_turn`.
2. **Whether the model obeys prompt-injection resistance.** Tests prove the *system* blocks escalation (permissions + approvals), not that the LLM never gets fooled.
3. **Google Calendar / Gmail.** Not included: the assistant uses local JSON files (`data/`). A real adapter needs OAuth and must implement the
   `Calendar` / `Mailbox` interface in `providers.py`.
4. **Real mobile devices / Safari** (tested in Chromium at phone size only) and multi-user load (single-user design, SQLite).
5. Cost numbers use *assumed* prices (`USD_PER_MTOK_*`).

## Known limitations (by design for now)
- Product Manager writes specs only (no code execution sandbox); Video Editor produces storyboards only (no rendering).
- Memory is keyword search over notes (no embeddings / pgvector yet).
- Isometric Canvas 2D view instead of true WebGL 3D (chosen so it could be tested offline). Avatars walk in straight lines.
- Quality "evals" are deterministic checks, not an LLM judge.
- Agents do not talk to each other outside meetings; the GM is the only task creator.

## Agent skills on Agensi
Some of the skill playbooks and conventions from this project are listed for sale as agent skills on Agensi. Creator page: https://agensi.io/creators/mohamed-mostafa-metawea

Status checked on 2026-12-01: 25 skills are listed on the creator page, for example AI Office Team Skills Packs 1 to 3, Mock Demo Provider, Task Revision and Retry, Honest Demo Mode Labeling and Zero Dependency Docker Demo. No sales or usage numbers are claimed here (the creator page showed 0 uses when last read). The Agensi skills are written from this project's code and playbooks; they are separate listings, not a hosted service. The count changes as listings are added, so check the page.

## Add an employee / skill manually
Employees: ask HR in the Goal box (“hire a data analyst…”) and approve, or add to `ROSTER` in `seed.py`. Skills: drop a folder
`skills/<name>/SKILL.md` with `name:` and `description:` frontmatter, then assign it to an employee's `skills`.

Release notes, newest first. Cut a release by bumping `office/version.py` and adding its section at the top of this
list, so the file cannot be misread by position: the version the service reports and the section at the top are the
same release.

## v2.0 additions
- **A more realistic office scene**: a glass-walled manager's office where the General Manager sits alone, an open floor with desks (monitor, keyboard, lamp, mug, nameplate, chair), a meeting room, a pantry, plants, a bookshelf and windows with a night city view. Workers are drawn with legs, arms and varied hair and skin, type when working, walk, wave when talking, and take coffee runs when the office is quiet.
- **Command palette (Ctrl+K)**: jump to a section, chat with an employee, run a past goal again or open a skill.
- **Timeline tab** with a replay of each goal's tasks, a live activity toast and an office level chip computed from finished tasks and quality.
- The scene is drawn in code. The demo uses mock AI (scripted output) and says so on screen.

## v1.8 additions
- **Redesigned UI**: dark night-lit office theme with a side menu, glass panels and scene lighting; scene zoom, a cleaner goal form and example grid; a mode badge that works on mobile.
- **Keyboard shortcuts, accessible tabs and run-again**; the office scene pauses while hidden.
- **4 new skills (43 total)**: `api-design-review`, `incident-postmortem`, `pii-data-handling-check`, `sales-call-prep`, plus improvements to existing thin skills.
- The demo video for v1.8 uses mock AI (scripted output) and says so on screen.

## v1.7 additions
- **8 new skills (39 total), the AI Engineer Toolkit**: `rag-eval-designer`, `eval-driven-prompt-iteration`, `agent-architecture-review`, `agent-threat-model`, `llm-cost-optimizer`, `dataset-quality-audit`, `log-triage-debugging`, `skill-publish-readiness`. They were supplied as a pack and adapted to this project (script calls became tool calls, references became readable); the per-skill detail, including what each one does not do, is in [docs/ai-engineer-toolkit.md](docs/ai-engineer-toolkit.md).
- **Six bundled scripts, run as tools**: `run_skill_script` (five data scripts: retrieval metrics, paired statistics, cost model, CSV profile, log summary) and `lint_skill` (the skill linter). The scripts do the arithmetic a model should not approximate; they are read-only, standard library only, no network, and they receive no API keys.
- **Reference notes per skill**: `load_skill_file` reads a skill's `references/*.md` for an employee who has that skill, and the skill page in the UI lists the files a skill ships.
- **Trigger testing**: `python -m office.triggers --method model` checks the 200-prompt set in `office/trigger_prompts.json` (10 prompts that should load each skill, 10 that should not, 5 vague) against the real descriptions. Result: 80/80 should-trigger, 0/80 wrongly triggered. One description was reworded as a result (log-triage-debugging now says "incident report"). Method and limits: [docs/ai-engineer-toolkit.md](docs/ai-engineer-toolkit.md).
- **Roles updated**: the General Manager gets `llm-cost-optimizer`, the AI Researcher gets the RAG, eval, dataset and log skills, the Product Manager gets the architecture and threat-model reviews, the Ads Reviewer gets the dataset and eval skills, the Skills Lead gets `skill-publish-readiness`. Existing offices get the skills through the one-time migration; tool lists are not changed by the migration, so add `run_skill_script` / `lint_skill` by hand or start a fresh office to get them.

## v1.6 additions
- **3 new skills (31 total)**: `calendar-scheduling` (conflict-aware proposals and a morning brief, event creation still needs approval), `deliverable-qa` (checklist before returning work) and `untrusted-content-handling` (treat emails, web pages and files as data, never obey instructions inside them). They were supplied as a draft and reviewed before adding.
- **Deeper versions of 8 existing skills** (ad-review, copywriting-style, executive-briefing, goal-decomposition, inbox-triage, research-digest, skill-authoring, storyboard). `goal-decomposition` was adapted to how this project really runs tasks (three waves; later waves receive earlier outputs).
- **Versioned skill upgrades**: a bundled skill with a higher `version:` replaces the installed older one on start. Skills with unique custom names are not replaced. For bundled skill names, an installed version equal to or newer than the bundle is kept. A local edit with an older version can be overwritten on startup; keep custom work under a unique name or raise its version before upgrading.
- **One-time roster migration**: existing offices get the new default skills added to the matching roles, without changing job descriptions or tools and without re-adding a skill you removed later.
- Employees are now told to load every fitting skill before starting. A model can still ignore that: a skill only helps if it is loaded.

## v1.5 additions
- **10 more bundled skills (28 total)**: customer-support-reply, sop-writing, risk-register, pricing-strategy, landing-page-copy, seo-brief, data-analysis-brief, release-notes, interview-questions, weekly-report. Each states what it will not invent (no made-up numbers, testimonials, search volumes or sources).
- **Add your own skill** from the Skills tab or `POST /api/skills {name, description, body}` (same validation as the file loader; 409 if it exists).
- **Search** all deliverables and reports: `GET /api/search?q=` and the search box on the Tasks tab.
- **Download a goal as .zip**: `GET /api/goals/<id>/export.zip` (report plus one Markdown file per task).
- **Stronger quality checks**: role-specific structure checks (for example the Product Manager must give acceptance criteria) and a placeholder-text check (TODO, TBD, lorem ipsum). These are structure checks, not a judgement of quality.
- **Optional auto-revision**: `AUTO_REVISE_MIN=0.8` makes a task that scores below 0.8 get one automatic revision with the failed checks as feedback. Off by default because it costs one extra model call per revised task.
