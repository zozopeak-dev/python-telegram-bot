# Telegram Runbook Approval Queue

Version a short runbook checklist in local SQLite. The example uses private chats only. It records declared check statuses, not proof that an external procedure ran. It does not deploy a bot or send outside the private command reply.

- An allowed owner uses `/stage BOOK-7 qa:open docs:pass` to create a checklist, or stages changed checks under the same code to replace the current revision. At most eight unique check labels of 24 characters are accepted. Reordering the same checks does not create a new revision.
- `/review BOOK-7` shows the current checklist to the owner and the configured reviewer pool. Keep the pool limited to reviewers entitled to all checklists in this database.
- `/approve BOOK-7 2` binds a decision to the exact current revision. Open checks block approvals. Two distinct allowed reviewers other than the owner are required, and superseding edits clear approvals. SQLite serializes competing writes.
- A lead's `/totals` gives counts without check labels, codes or IDs. These counts do not certify production readiness. The database holds current state only, not a durable approval history.

Keep the database and any token local and private. Do not use real names or secrets as check labels. To reproduce the offline synthetic demo from the feature branch:

```sh
python -m pip install -e .
python -m unittest -v test_runbook_approval_queue
python test_runbook_approval_queue.py --demo ./runbook-demo
```

Open `supersede.html` and `complete.html`. The transcripts come from real Telegram update handling against a simulated Bot API.
