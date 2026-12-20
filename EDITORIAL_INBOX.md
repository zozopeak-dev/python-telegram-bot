# Editorial Inbox for Telegram

A private editorial workflow on `python-telegram-bot` 22.8 and SQLite. Contributors submit and track ideas; editors review and tag-filter the inbox, assign a production desk, and reserve a planning day. Nothing is automatically published or sent to a channel. The new example is GPL-3.0-or-later and upstream license files are retained.

| Step | Command |
|---|---|
| Submit | `/idea reel gear Compare two microphone placements` |
| Review | `/board review gear`, then `/decide 1 approve` or `/decide 1 decline REASON` |
| Assign | `/assign 1 video` if `video` is an approved desk alias |
| Plan | `/slot 1 2027-01-04`; `/unslot 1` releases the date |
| See your submissions | `/myideas` |
| Export planning days | `/calendar 2027-01-04 2027-01-10` (both dates included) |

The board supports `reel`, `short`, `blog` and `newsletter`. For a given publication channel it reserves at most one idea per date; an assigned idea may be moved to another open date. Duplicate title normalization is scoped to the submitter and does not reveal another person's inbox. The calendar is an editor-only `.ics` snapshot with all-day entries labeled by internal idea number and channel. It leaves out idea titles, contributor IDs, desk aliases and review notes. Import into a dedicated planning calendar and refresh the earlier snapshot when the board changes; importing does not schedule a social post or synchronize deletions.

## Offline demo

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install 'python-telegram-bot==22.8'
python -m unittest -v editorial_inbox_test.py
python editorial_inbox_test.py --demo /tmp/editorial-demo
```

Open `intake.html`, `planning.html`, and `calendar.html`. The demo feeds synthetic updates through the actual command handlers, including a double-booking rejection and recovery. It uses no network requests to Telegram and no real bot token.

## Optional private deployment

No deployment is part of the demo. A real operator must approve the participants and review storage/retention first. The bot receives titles and IDs through Telegram and stores them in a local database; do not submit credentials or sensitive briefs. Put the DB and backups in a private directory. Set `TELEGRAM_BOT_TOKEN`, `EDITORIAL_EDITOR_IDS` (required), `EDITORIAL_AUTHOR_IDS` (optional comma-separated numeric IDs), and `EDITORIAL_DESKS` (required comma-separated lowercase aliases). Start one polling process only: `python editorial_inbox.py --db /path/to/private/editorial.sqlite --poll`. There are no group commands, scheduled sends or social posting integrations.
