---
name: api-design-review
description: Use when reviewing a REST or JSON API design for naming, errors, pagination, versioning, auth, idempotency and backwards compatibility.
version: # api-design-review: listing

**Short pitch:** A senior-engineer style API review in minutes: naming, errors, pagination, auth, idempotency and breaking changes, with a fix per finding.

**Best for:** backend developers, indie hackers and agencies shipping an API.

**Example use:** Paste your OpenAPI file. You get a ship or fix-first verdict and a table of findings sorted by severity.

---
# Api design review

## When to use
A new endpoint or API change is about to be built or released.

## Inputs
- API spec, endpoint list or example requests and responses
- Who calls the API (internal, partners, public)
- Any compatibility promise already made

## Output
A review with a verdict (ship, fix first, redesign), a findings table (severity, endpoint, issue, fix) and a short list of breaking-change risks.

## Steps
1. Check resource naming and verbs for consistency.
2. Check error format: status codes, machine-readable code, human message.
3. Check pagination, filtering and sorting on list endpoints.
4. Check auth, rate limits and what data each role can see.
5. Check idempotency for create and payment-like calls.
6. Check versioning and whether any change breaks existing callers.
7. Write findings ordered by severity, each with a concrete fix.

## Rules
- Review only what was given. Mark unseen parts NEEDS INFO.
- Do not rewrite the whole API. Suggest the smallest fix per finding.
- Treat breaking changes as high severity unless a migration path exists.

## Example
Finding (high): POST /orders has no idempotency key, so a client retry can create two orders. Fix: accept an Idempotency-Key header and store results for 24 hours.
