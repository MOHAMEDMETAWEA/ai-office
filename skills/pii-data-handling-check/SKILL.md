---
name: pii-data-handling-check
description: Use when checking a dataset, prompt, log or document for personal data before sharing, storing or sending it to a model or vendor.
version: # pii-data-handling-check: listing

**Short pitch:** Screen any dataset, prompt or log for personal data before it leaves your hands. Get a redaction plan and a clear go or hold.

**Best for:** developers, analysts and founders who send data to models or vendors.

**Example use:** Paste a CSV header and 10 sample rows. You get the PII columns, their risk, and exactly what to mask. Screening aid only, not legal advice.

---
# Pii data handling check

## When to use
Before you share, upload or log something that may contain personal data.

## Inputs
- The text, schema or file description
- Where it will go (vendor, model, public, internal)
- Applicable rules if known (for example GDPR)

## Output
A report: PII found (type, where, risk), what is safe to keep, a redaction plan, and a go / hold / do-not-send verdict.

## Steps
1. List every field or span that is personal data: names, emails, phones, IDs, locations, health or financial data.
2. Rate each by risk and by who will see it.
3. Propose the minimum change: remove, mask, hash or aggregate.
4. Check retention and who could access the data later.
5. Give a verdict and the exact redaction steps.

## Rules
- Never repeat the personal data in the report. Refer to it by field or position.
- This is a screening check, not legal advice. Say so.
- When unsure whether something is personal data, treat it as personal data.

## Example
Finding: column 'phone' contains full numbers; shared with an outside vendor. Fix: drop the column or keep the last 2 digits. Verdict: hold until redacted.
