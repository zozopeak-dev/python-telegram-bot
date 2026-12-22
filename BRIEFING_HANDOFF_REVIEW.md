# Telegram Briefing Handoff Review

An offline example in which one assigned person verifies a briefing's local evidence codes and a different person accepts that exact revision. It is not a source verifier, does not open links, and never sends a real briefing or Telegram message. The mock Bot API is injected in tests, with no live token or polling entry point.

- Author: `/stage SHIP-7 0 {"label":"Release handoff","sources":["QA-12","BUILD-4"]}` stages a synthetic briefing. Revision 0 means absent. A later edit uses the current revision and returns to evidence review. Reordering unchanged source codes doesn't create a new revision.
- Evidence verifier: `/brief SHIP-7` shows the assigned briefing privately. `/verify SHIP-7 1 QA-12 BUILD-4` attests to the complete staged set, or `/return SHIP-7 1 source-stale` returns it for correction. The example tracks the attestation; it cannot independently confirm source quality.
- Recipient: `/brief SHIP-7` reveals the label and source codes only after verification. `/take SHIP-7 1` accepts and seals the exact revision. Retry at the same revision is idempotent; a sealed briefing is never overwritten.
- Observer: `/totals` returns state counts with no source codes, labels or participant IDs. Groups and unrelated users are ignored.

Verifier and recipient are distinct for each code. The SQLite transaction makes editing and accepting the same revision mutually exclusive. The local database includes synthetic labels, codes, actor IDs and an audit sequence, and is not encrypted by this example.

```sh
python -m pip install -e .
python -m unittest -v test_briefing_handoff_review
python test_briefing_handoff_review.py --demo ./briefing-handoff-demo
```

The offline test writes `review.html`, `handoff.html`, and `transcript.json` from actual Bot API handler replies.
