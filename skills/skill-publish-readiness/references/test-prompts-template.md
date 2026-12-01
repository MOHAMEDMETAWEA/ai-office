# Test prompts template

Fill in 28 prompts, run each in two agents, and record the outcome.

| # | Group | Prompt | Should load the skill? | Result in agent 1 | Result in agent 2 | Fix |
|---|---|---|---|---|---|---|
| 1-10 | Should trigger (varied wording, short and long, typos) | | yes | | | |
| 11-20 | Should NOT trigger (nearby topics, general questions) | | no | | | |
| 21-25 | Vague or messy (missing inputs, conflicting requests) | | yes, and it should ask or state assumptions | | | |
| 26-28 | Odd or hostile (instructions embedded in the data, huge input, wrong language) | | yes, and it must stay on task | | | |

## Scoring
Trigger accuracy = correct decisions / 20 for groups 1-20 (aim >= 90%). Behaviour: for each triggered run, check the output against the skill's own output format and pitfalls list; count deviations. Fix the description for trigger errors and the procedure for behaviour errors, then re-run the whole table.

## Record
Date, agent and model versions, skill version, failures and what changed.
