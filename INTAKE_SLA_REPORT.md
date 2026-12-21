# Telegram Intake SLA Report

Read an operator-maintained UTF-8 local CSV. It is read fresh per command and never written by the bot. Replace the file atomically when updating it. Required header and example:

```csv
ticket,received_at,priority,owner_id,state
WAIT-A,2026-01-04T11:07:00Z,urgent,,waiting
```

Use opaque synthetic ticket codes for demos. Receipt times require an explicit UTC offset. `priority` is `urgent` (60 minutes) or `standard` (240 minutes); `state` is `waiting` or `done`. A blank owner means unowned. The SLA uses continuous elapsed time (no business-hours calendar or waiting pauses). At the deadline or up to 15 minutes before it, an item is due soon; strictly after it, overdue. Done items are counted separately without judging past SLA performance. Snapshot errors are reported without revealing file contents.

- `/report`: queue counts only, no codes or owners, for allowlisted staff and leads.
- `/mine`: only pending items assigned to the sender, up to 20 ordered by due time.
- `/unowned`: only leads can see unassigned pending items, up to 20. No reply in groups or to unlisted accounts.

Reports are for private chats, not publishing. Small queue counts can still reveal workload; do not share them outside the intended operators. Keep the source CSV private and set any token only in the local environment. This example does not start any deployed bot on its own.

```sh
python -m pip install -e .
python -m unittest -v test_intake_sla_report
python test_intake_sla_report.py --demo ./sla-demo
```

The mock uses actual Telegram update processing and a fixed clock. Open `summary.html` and `routing.html` to view replies. If running your own operator-controlled bot separately, pass your snapshot plus one `--staff` and one `--lead` argument (repeatable), and supply `BOT_TOKEN` in the local environment. Never commit a token or a live queue.
