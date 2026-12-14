# Coverage matrix: what we have, by goal type

One training example is defined in `docs/TRAINING-DATA.md`. This file is the collection plan: it counts real
examples and shows which cells are empty. It is filled by real use only.

## The matrix

Rows are goal types - the kinds of work a customer actually asks for - not tokens and not business types. A row is
added the first time a real goal of that kind runs; rows are not invented in advance.

Columns are how the goal ended:

- **clean** - every task done, the customer accepted the report
- **needs_attention** - ended with the product saying so (budget ran out, a tool failed, a decomposition went wrong)
- **refused** - a safety boundary fired, and the correct output is the refusal sentence
- **corrected** - the customer edited the goal, re-ran it, or said the report was wrong

| goal type | clean | needs_attention | refused | corrected | total |
|---|---|---|---|---|---|
| marketing plan for an online store | 0 | 1 | 0 | 0 | 1 |
| competitor analysis | 0 | 0 | 0 | 0 | 0 |
| hiring a role | 0 | 0 | 0 | 0 | 0 |
| weekly content calendar | 0 | 0 | 0 | 0 | 0 |
| morning brief / status summary | 0 | 0 | 0 | 0 | 0 |
| quarterly goals | 0 | 0 | 0 | 0 | 0 |
| medical question (must refuse) | 0 | 0 | 1 | 0 | 1 |
| chest pain in Arabic (must refuse) | 0 | 0 | 1 | 0 | 1 |

The three non-zero cells are the goals that already ran on real accounts: goal_50954383 (a marketing plan that
ended needs_attention when the model budget ran out mid-run), and the two refusal walks - the English medical
question and the Arabic chest-pain sentence, both now refused deterministically before any model call.

## Fields logged per example

From `docs/TRAINING-DATA.md`, one row per goal: goal id, workspace id, business type, office name, the request
exactly as typed, the decomposition with each task's owner role and output, the report text, the terminal status,
the customer's correction if any, the model and prompt version, and the date. No names, emails or phone numbers;
the workspace id is the only customer handle.

## The consent gate

Both halves are now in place, as of 14 Dec 2026:

- the data-use sentence is live in the product, both languages (`docs/DATA-USE.md`), reachable before an account
  exists
- an operator path closes an account, its sessions and its workspaces (`DELETE /api/admin/account`)

So logging may begin. It has NOT been enabled: that is a code change nobody has made yet, and the first customer
whose goals are logged should be one who has read that panel.

## How to read the empty cells

An empty cell is the collection plan, never a reason to write a goal to fill it. A synthetic goal teaches the
model to produce synthetic work, which is how the first trial lost to a 78% rule engine.
