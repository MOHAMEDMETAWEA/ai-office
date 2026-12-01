# Risk scales

## Likelihood (1-5)
1 Requires insider access or an unrealistic chain. 2 Needs unusual skill and luck. 3 A motivated outsider could do it with moderate effort. 4 Easy for anyone who can place content in a source the agent reads. 5 Happens in normal use or has already been observed.

## Impact (1-5)
1 Minor annoyance, easily reversed. 2 Limited data or cost, reversible within a day. 3 Exposure of one customer's non-sensitive data, or meaningful cost. 4 Exposure of sensitive or regulated data, financial loss, customer-visible harm. 5 Large-scale breach, irreversible loss, legal or safety consequences.

## Bands and decisions
1-6 low: accept or schedule. 7-12 medium: mitigate within the next release. 13-19 high: mitigate before launch or add a compensating control with an owner. 20-25 critical: no-go until fixed.

## Detectability modifier
If a failure would be invisible without logs (silent data leak), raise the score by one band or add a monitoring requirement.
