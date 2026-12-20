# Telegram Daily Brief Desk

A Python Telegram Bot example for turning a reviewed local CSV queue into a dated daily brief. The host configures the available queues and reviewer IDs. Approved reviewers work in private chats; no handler posts to a channel or group. This branch ships an offline test harness, not a deployed bot or a polling entry point.

1. `/queues` lists named local sources without revealing paths.
2. `/preview studio 2026-12-20` summarizes blocked, overdue, due today and later work, prioritizing each lane. It stores the exact preview text as a new SQLite revision. Completed items contribute a count only. The preview shows up to ten actionable items and gives an explicit count for any omitted items.
3. `/approve 1` explicitly approves that revision. If another preview was made for the same queue, the older revision can no longer be approved or exported.
4. `/export 1` returns only the approved snapshot, as a plain UTF-8 text attachment in the reviewer's private chat. It does not publish or re-read the queue at export time. An approval covers the saved revision, not later changes to the source file.

CSV columns: `item_id,status,priority,due,public_summary`. Optional `private_notes,owner_email` columns are deliberately ignored. Status is `open`, `working`, `blocked` or `done`; priority is `high`, `medium` or `low`. Use dates like `2026-12-20` or leave due dates empty. Each public summary must be a single line; its author still needs to keep private data out. The explicit review date keeps the result independent of the host timezone. Leave the SQLite store private and back it up as needed; it contains revision text and reviewer IDs. Never publish real queue files or tokens in this repository.

With this fork installed in a virtual environment, run the mock-only demo:

```sh
python -m pip install -e .
python -m unittest -v daily_brief_desk_test.py
python daily_brief_desk_test.py --demo /tmp/daily-brief-demo
```

The demo uses actual PTB update dispatch against an in-process fake Bot API. `preview.html` demonstrates a blocked premature export, `export.html` shows the reviewer approval and exact export, and `refresh.html` shows why an old revision can no longer be exported. No network connection, bot token, account or live Telegram channel is required. Upstream GPL-3.0 retained.
