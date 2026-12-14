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
- Poll for a value you know is coming, never for an absence. Waiting for the account chip to say "Sign out" is
  waiting for the session, not for the page: doRefresh fills the goals list after that, so a single read in between
  says the account has nothing. Run 191 failed that way ("account A after switching back: goals showed 0") and the
  same commit passed twice around it. Where a value is expected, poll for it with a deadline and assert on the last
  reading. Where an absence is expected, read once and assert immediately: a poll for zero passes before the leak
  arrives and proves nothing. With the wait in place, a repeat is the product's refresh, not the test's timing, and
  the next move is to treat it as a bug rather than re-wait.
- The sheet's markup stays in the DOM after `closeModal()`, so a closed sign-in form is a hidden `#aem`, not a
  missing one. Waiting for it after clicking Sign out burns the whole timeout and reads like a slow page. Run 170
  reported `64 x locator resolved to hidden <input id="aem" ...>` for exactly this. Sign out, wait for `#asin`,
  click `#asin`, then wait for `#aem` to be visible.
- Known instance of a test pinning a seeded value as truth: `tests/test_v14.py` asserts `"Youssef" in used_by`, which
  is a seeded skill assignment asserted by a person's name. Recognise the pattern before copying it: a test that
  asserts the seeded value makes the next rename look like a regression.
- Look at the screen, not only the assertion. Two defects on 13 Dec were invisible to 323 passing tests and obvious in
  one screenshot: the budget rendered its reset as "1:59 AM your time" because the timestamp was truncated with int()
  instead of rounded, and the seeded General Manager still carried a real person's name on the floor of a test tenant
  that a stranger can open. Render the page, look at it, and take the screenshot before saying the wording works.
- A claim on screen with nothing behind it is the most productive defect in this codebase. Three instances on 13 Dec:
  the office owner's name was displayed and never derived from the account, so every new customer's office carried the
  same person's name until they noticed; the aliases edition label described bytes it did not match; and the header
  showed "LLM calls today = N/50" while nothing enforced that budget, so a run crossed the line and died on the
  provider's own 429 with a red task. The question that finds them is not "does the test pass" but "what is this
  screen claiming, and what makes that claim true". Ask it about every number, name and label the page renders.
- The defect that started this list was found by asking what a brand-new customer sees on their first screen, not
  by asking what a test asserts. That question found the owner name standing in for theirs, a General Manager seeded
  with the owner's name, and a README line documenting the default as a feature. None of the three had a failing test
  until it was found, which is why the question is worth asking before every release.
- A test that touches the live database creates what it uses in a tenant whose name marks it as a test tenant
  (company name prefixed `zz-test-`), and drops it in teardown whether it passed or failed, the same way the class
  cleanups put config back. On 13 Dec an orphan probe left three accounts and three tenant schemas on the live
  database. They were deleted on 13 Dec with the counts recorded: 3 users, 3 memberships, 3 sessions, and 3 schemas
  holding 39 table rows (9 seeded employees, 4 to 8 audit rows, 2 schedules and 2 meta rows each). Debris like that
  is how a test row ends up in a query someone wrote for a customer, and the demo is public.
- A rename and every test that names the old value land in one commit. On 13 Dec a seeded employee was renamed in
  one commit and the test that looked the employee up by name followed in the next, so the run in between was red by
  construction; with the audit test also red that evening, three consecutive runs failed for avoidable reasons. A red
  run you cannot explain trains everyone to ignore red, so the split is never worth it.

## Known gaps

- **Language is per browser, not per account.** `web/index.html` reads `LANG` from `localStorage`, so a customer
  whose account is Arabic gets an English office until they find the عربي button. Parked on purpose while there is
  one user; the trigger to fix it is the first real signup, and the fix is an account field that wins over the
  browser, not a louder language button. Do not let an Arabic-speaking customer be the one who finds it.
- **Costs are USD estimates from assumed token prices**, shown on the Stats and task screens. That is an internal
  number, not a claim about anyone's money, because nothing is priced to a customer yet. It becomes a real claim
  the moment the hosted plan is sold, and then it must read in the customer's currency.

- **Binary files cannot be added to this repo through the web upload page.** On 14 Dec 2026 an upload of a 332 KB
  PNG and then a 100 KB JPEG each staged fine and then failed the commit with HTTP 400, four attempts across two
  browser sessions, while text edits through the same editor committed normally. Until that changes, a screenshot
  or other binary goes in with a git client using the owner's own credentials, not through the browser.
