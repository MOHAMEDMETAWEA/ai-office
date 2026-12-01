# Golden set guide

## Columns (CSV or JSONL)
query_id, question, gold_answer, evidence_ids (list), answerable (true/false), type (lookup / comparison / multi-hop / numeric / procedural), difficulty (1-3), source (real / expert / synthetic), language, created_at, labeler.

## Sampling plan for 200 items
- 120 lookup, 30 multi-hop or comparison, 20 numeric or table, 30 unanswerable (the corpus truly lacks the answer).
- At least 30% real user phrasing, including typos, abbreviations and vague questions.
- Cover every major document family and language roughly in proportion to traffic, with a floor of 10 items each.

## Failure taxonomy (tag every wrong answer with exactly one primary label)
R1 retrieval miss, R2 evidence found but ranked too low, R3 context overload or duplicates, G1 hallucination despite good context, G2 misread or wrong reasoning, G3 incomplete answer, A1 answered an unanswerable question, A2 refused an answerable question, C1 citation does not support the claim, S1 stale or superseded source, M1 multi-hop failure, F1 format or length violation.

## Labelling guideline template
State: what counts as relevant evidence (contains the facts needed, not merely the topic), how to treat partial evidence, what counts as unanswerable, how to record several valid chunks. Include 5 worked examples and 3 borderline cases with the decision.

## Maintenance
Version the set, never edit past versions, record which corpus snapshot it matches, and re-validate evidence ids after re-chunking (map by content hash).
