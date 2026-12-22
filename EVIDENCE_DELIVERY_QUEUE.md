# Evidence Delivery Queue (offline example)

This example for python-telegram-bot runs the real command handlers against an in-process Bot API substitute. It demonstrates approvals, retries and receipts on synthetic evidence IDs. It reads no attachments, never invokes a delivery service and does not poll Telegram. A receipt is a test role's acknowledgement in SQLite, not evidence of external delivery.

```sh
python -m pip install python-telegram-bot
python -m unittest -v test_evidence_delivery_queue
python test_evidence_delivery_queue.py --demo ./evidence-trial
```

| Role | Example commands |
| --- | --- |
| Sender | `/stage PACK-7 SET-A`, `/review PACK-7`, `/dispatch PACK-7 1 retry` or `/dispatch PACK-7 1 accepted` |
| Reviewer | `/review PACK-7`, `/approve PACK-7 1` |
| Receipt role | `/receipt PACK-7 1` |
| Lead | `/totals`, counts only |

Commands use disjoint synthetic roles in private chats; group/outside messages produce no response. Updates to a pre-handoff package reset approval and attempts and must be reviewed on the new revision. A retry records a simulated unsuccessful attempt; `accepted` moves to receipt-pending. At most three attempts are recorded. An accepted attempt and any later repeat share the same package/revision reference, and a receipt can be acknowledged again without changing counts. A different label after handoff needs a new package ID. This is a local simulation, not a production outbox, delivery guarantee, bot deployment, attachment store or authorization design.
