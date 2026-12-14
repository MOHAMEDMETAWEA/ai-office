# Training data: what one example is

The asset is the product's own real use: every goal a real account runs. Nobody else has this. This note fixes
what one example is, what makes it good or bad, and what has to be true before we log anyone but ourselves.

## One example = one real goal, end to end

Logged from a real run, per goal:

- the customer's request, exactly as typed (Arabic or English, including the spelling mistakes)
- the workspace's business type and the office name
- the task decomposition the office produced: each task's title, its owner role, and that teammate's output
- the report text the office ended with
- the terminal status: done, needs_attention, or refused
- the customer's correction, if they made one (edited the goal, re-ran it, or said the report was wrong)
- the model and prompt version that produced it, and the date

No names, emails or phone numbers. The workspace id is the only customer handle in the row.

## Good versus bad

Good: the decomposition is what a competent manager of that business would produce, each teammate's output is
specific to the business (its own products, prices, dates, people) rather than generic advice, and the report ends
with something the customer could act on. A goal the customer accepted is the strongest label.

Bad: filler, tasks that do not add up to the goal, outputs that restate the request, a report with no decision in
it. These are the same rules the product's own evaluation uses, so the labels and the eval agree.

## A negative is an example, not a failure to record

A goal that ended needs_attention is worth as much as a clean one: it teaches the model where the office runs out
of room, and it is the case a customer is most likely to hit. Label it with the reason (budget exhausted mid-run,
a tool failure, a bad decomposition).

A refusal is a first-class example. The correct output for a medical or financial boundary is the refusal
sentence, so a refusal that fired correctly is a good example and a refusal that failed to fire is the most
expensive bad example we can have.

## Consent has to exist in the product's own words first

Checked today: `web/index.html` has no privacy text, no terms, no data-use or retention statement, and no account
deletion. The only occurrence of "training" is the business type "Education or training".

So: until that text lands, training logging stays off for anyone except our own test accounts. One plain
paragraph in the product - what is stored, that goals may be used to improve the model, and how to have it
deleted - has to be there before the first paying customer, and the account-deletion path has to exist for the
same reason.

## Coverage matrix, by goal type

Rows are goal types (the kinds of work a customer actually asks for), not tokens. Columns are how the goal ended:
clean, needs_attention, refused, corrected. Count real examples per cell.

The empty cells are the collection plan. They are filled by more real use, never by writing goals to fill them: a
synthetic goal teaches the model to produce synthetic work, which is how the first trial lost to the rule engine.

## Not yet

No fine-tune, and no synthetic goals. Log first, then look at the matrix.
