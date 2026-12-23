# Telegram Evidence Expiry Triage

A local Bot API example for tracking synthetic checklist evidence with an explicit UTC expiry. Evidence is fresh, due soon (within 24 hours), or expired (at and after the expiry). The injected clock makes boundary tests reproducible. It does not fetch or validate the evidence itself and sends no Telegram messages.

- Owner: `/evidence QA-7` shows scoped current evidence. `/refresh QA-7 1 QA-NEW 2026-12-27T00:00:00Z` proposes a new distinct code using the current revision. A pending proposal does not extend existing evidence. New expiry must be within 30 days.
- Assigned reviewer: `/approve QA-7 2` activates the exact pending proposal only while it is valid. Both replacement and approval advance the revision in a transaction. Accepted or retired codes cannot be reused for the same item.
- Observer: `/totals` returns aggregate counts only. The pending count includes still-pending expired proposals that need owner attention. Group commands and unknown users are ignored.

The database stores local codes and expiries and isn't encrypted by this example. This example has no live token or service entry point.

```sh
python -m pip install -e .
python -m unittest -v test_evidence_expiry_triage
python test_evidence_expiry_triage.py --demo ./evidence-expiry-demo
```

The last command produces `expiry.html`, `refresh.html`, and `transcript.json` from actual offline reply handling.
