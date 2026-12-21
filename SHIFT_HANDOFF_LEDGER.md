# Telegram Shift Handoff Ledger

An offline example for offering ownership of an unresolved ticket to its designated backup. It stores only operator-chosen ticket codes, staff IDs, revision and offer expiry in local SQLite. There are no automatic notifications or outbound group messages.

- `/add INV-31 802` creates a ticket you own with a separate allowlisted backup.
- `/offer INV-31 1` opens a 30-minute offer at revision 2. The current owner stays responsible until the backup accepts.
- `/queue` lists your open tickets and live incoming offers, up to 20 by code. `/accept INV-31 2` applies only to a live offer and its exact revision.
- `/cancel INV-31 2` withdraws the pending offer. `/close INV-31 2` closes the current ticket as owner. Every mutation advances the revision. Closing cancels any pending offer. The previous owner becomes backup after acceptance; they can no longer close the ticket.
- `/summary` shows counts only and requires the lead role in the staff allowlist. The bot ignores groups and nonstaff. SQLite serializes competing writes: an offer can't be accepted and canceled at the same revision.

The sample uses a fixed clock; expiry is exclusive. Ticket codes are globally unique within one database. Read-only queries are private, but the database is not encrypted by this example, so protect the file. The integration factory accepts explicit staff/lead ID sets. The command below starts only the offline test, with no deployed token or service.

```sh
python -m pip install -e .
python -m unittest -v test_shift_handoff_ledger
python test_shift_handoff_ledger.py --demo ./shift-demo
```

Open `offer.html` and `accept.html`. These show actual Telegram update handling with a mock Bot API, including a rejected stale acceptance and the backup taking ownership at the current revision.
