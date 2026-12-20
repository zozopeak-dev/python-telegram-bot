# Triage Desk for Telegram

A private-chat example for small project teams using `python-telegram-bot` 22.8. It combines ticket intake, a priority queue, status history, and an export that leaves out reporter identifiers and message descriptions. SQLite runs locally. The example is provided under GPL-3.0-or-later; the upstream project's license notices remain intact.

| Role | Commands |
|---|---|
| Approved reporter | `/new website urgent Checkout button returns an error`, `/mine`, `/status 1` |
| Approved staff | Same reporter commands, plus `/queue`, `/queue closed`, `/move 1 working`, `/move 1 closed`, `/history 1`, and `/export` |

The queue shows the first 15 tickets sorted urgent, normal, low, then oldest first. Its default view excludes closed tickets. Staff can reopen a closed ticket as `working`. Transition history is recorded with timestamps, but is not a full audit log of actor identities. The bounded export sends a JSON summary to the requesting staff member in their private Telegram chat. It includes ticket IDs, categories, priorities, statuses and timestamps. No exports, alerts or replies are sent automatically to a group, channel or third party.

## Demo without Telegram credentials

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install 'python-telegram-bot==22.8'
python -m unittest -v triage_desk_test.py
python triage_desk_test.py --demo /tmp/triage-desk-demo
```

Open `intake.html`, `work.html`, and `privacy.html`. The transcript renderer displays the actual outputs from Telegram update dispatch using a simulated transport. It never contacts Telegram. The tests cover access isolation, ticket persistence, queue ordering, transitions, export fields, invalid input, and the open-ticket cap.

## Optional deployment by an authorized operator

Review privacy and retention rules before collecting real support messages. A running bot processes message text on Telegram and stores the description and reporter ID in the local database. Only add approved participants. Keep the database, exports and backups out of source control, and place the database in a private directory accessible only to the bot operator. Existing database file permissions remain unchanged; enforce private permissions for any imported database. Do not use this example for passwords or sensitive support cases.

Set `TELEGRAM_BOT_TOKEN`, `TRIAGE_STAFF_IDS` (required) and, optionally, `TRIAGE_REPORTER_IDS` locally. The allowlists are comma-separated numeric user IDs. Then explicitly launch `python triage_desk.py --db /path/to/private/triage.sqlite --poll`. Use a single polling process. Nothing was deployed as part of the demo, and the demo needs no token.
