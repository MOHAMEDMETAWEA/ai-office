# Runbook

Operational facts about this service, each one learned by doing it.

## Deploying

- During a deploy the previous instance can still answer for a few seconds, so a page that looks stale is a
  swap window, not a cache: reload once before concluding anything. The service already sends
  `Cache-Control: no-store` on every response, so a browser holding a cached copy is not the explanation.
- `GET /api/health` reports `version`, the value in `office/version.py`. Ask the running service what it is
  running instead of reading a dashboard, and never cite a build from memory.

## Proving durability after a change

1. Create an account, set up a company, run a goal to `done`, and record the report's sha256.
2. Suspend the service, confirm `GET /api/health` returns 503 three times, then resume.
3. Confirm a fresh process booted (the Render log prints `AI Office running at http://0.0.0.0:10000` with a
   new instance id), then sign in and compare the company, the goal status and the report sha256 with step 1.
   Same report means the state lives in Postgres, not in the process.

## Refusals

- A goal the rules refuse or want clarified is answered in the `POST /api/goals` response itself, with
  `status` and `message`. Do not turn that into a queued goal that turns red a minute later: a product that
  refuses someone without telling them has taken the work and given nothing back.
