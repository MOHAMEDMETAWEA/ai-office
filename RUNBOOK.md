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

## Tests

- `tests/test_ui_switch.py` exists because two account leaks shipped in one evening and two people read past both
  in screenshots. It switches accounts, reads every account-scoped field, and names the one that disagrees. Add to
  its field list whenever a new account-scoped field is rendered, or the check quietly stops covering the page.
- A UI test that clicks before `window.__office.live` is a race by construction: the handler is not bound yet, the
  sheet never opens, and the next wait fails on an element that is in the DOM but hidden. Wait for the flag, then
  for the control to be visible, then act.
- Known instance of a test pinning a seeded value as truth: `tests/test_v14.py` asserts `"Youssef" in used_by`, which
  is a seeded skill assignment asserted by a person's name. Recognise the pattern before copying it: a test that
  asserts the seeded value makes the next rename look like a regression.
- The defect that started this list was found by asking what a brand-new customer sees on their first screen, not
  by asking what a test asserts. That question found the owner name standing in for theirs, a General Manager seeded
  with the owner's name, and a README line documenting the default as a feature. None of the three had a failing test
  until it was found, which is why the question is worth asking before every release.
- A rename and every test that names the old value land in one commit. On 13 Dec a seeded employee was renamed in
  one commit and the test that looked the employee up by name followed in the next, so the run in between was red by
  construction; with the audit test also red that evening, three consecutive runs failed for avoidable reasons. A red
  run you cannot explain trains everyone to ignore red, so the split is never worth it.
