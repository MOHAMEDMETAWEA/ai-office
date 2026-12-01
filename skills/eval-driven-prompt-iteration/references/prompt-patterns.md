# Prompt patterns: when they help and when they hurt

| Pattern | Helps when | Can hurt when |
|---|---|---|
| Explicit numbered requirements | many constraints, format rules | the list is long and contradictory |
| Output example | format must be exact | the model copies the example's content |
| Few-shot examples | style or edge-case behaviour is hard to describe | examples are unrepresentative; they eat context; order bias |
| Counter-example ("do not ...") | a specific recurring mistake | used as the main instruction: positive instructions work better |
| Task decomposition into steps | multi-part reasoning or extraction | simple tasks: adds latency |
| Ask for reasoning before the answer | maths, logic, multi-step decisions | latency and cost; some models already reason internally |
| Self-check step | structured output, constraint satisfaction | the model rubber-stamps its own answer: pair with code validation |
| Delimited data sections | untrusted or long input | delimiters collide with the content: choose unusual ones |
| Structured output with validation | downstream code consumes the result | schema too strict: allow an explicit "unknown" value |
| Clarify-or-proceed rule | inputs are often incomplete | the model asks too often: define the threshold |

## Few-shot selection rules
Cover each slice, include one failure-prone case, vary length and phrasing, keep them correct, and test with and without them; examples that help on dev may leak into the eval set, so keep them disjoint.
