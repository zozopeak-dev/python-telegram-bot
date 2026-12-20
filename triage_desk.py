# SPDX-License-Identifier: GPL-3.0-or-later
"""An opt-in, private-chat Telegram support desk backed by local SQLite."""
from __future__ import annotations
from contextlib import contextmanager
import argparse
import io
import json
import os
from pathlib import Path
import sqlite3
from telegram import Update
from telegram.ext import Application, CommandHandler

CATEGORIES = ('website', 'content', 'data', 'other')
PRIORITIES = ('low', 'normal', 'urgent')
TRANSITIONS = {'new': {'working', 'closed'}, 'working': {'new', 'closed'}, 'closed': {'working'}}
USAGE = ('Triage Desk · Private support\n'
         '/new category priority description · open a ticket\n'
         '/mine · list your tickets\n/status ID · view a ticket\n'
         'Categories: website, content, data, other. Priorities: low, normal, urgent.')
OPS = '\nStaff: /queue [status|all], /move ID status, /history ID, /export (summary JSON).'


class Desk:
    def __init__(self, path):
        self.path = Path(path)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS ticket (
                id INTEGER PRIMARY KEY, owner INTEGER NOT NULL, category TEXT NOT NULL,
                priority TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
                created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                CREATE INDEX IF NOT EXISTS by_owner ON ticket(owner, id);
                CREATE TABLE IF NOT EXISTS event (
                id INTEGER PRIMARY KEY, ticket INTEGER NOT NULL REFERENCES ticket(id), previous TEXT,
                status TEXT NOT NULL, changed TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);''')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, owner, category, priority, description):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT COUNT(*) FROM ticket WHERE owner=? AND status!='closed'", (owner,)).fetchone()[0] >= 20:
                raise ValueError('Ask staff to close an existing ticket before opening another (20 open tickets per reporter).')
            tid = db.execute('INSERT INTO ticket(owner,category,priority,description) VALUES(?,?,?,?)', (owner,category,priority,description)).lastrowid
            db.execute("INSERT INTO event(ticket,status) VALUES(?,'new')", (tid,))
        return tid

    def get(self, tid, owner=None):
        with self.db() as db:
            if owner is None:
                return db.execute('SELECT * FROM ticket WHERE id=?', (tid,)).fetchone()
            return db.execute('SELECT * FROM ticket WHERE id=? AND owner=?', (tid,owner)).fetchone()

    def query(self, owner=None, status=None, limit=15):
        where, args = [], []
        if owner is not None:
            where.append('owner=?'); args.append(owner)
        if status == 'open':
            where.append("status!='closed'")
        elif status and status != 'all':
            where.append('status=?'); args.append(status)
        with self.db() as db:
            order = "CASE priority WHEN 'urgent' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id"
            sql = 'SELECT * FROM ticket' + (' WHERE ' + ' AND '.join(where) if where else '')
            sort = ' ORDER BY ' + (order if owner is None else 'id DESC')
            return db.execute(sql + sort + ' LIMIT ?', (*args, limit)).fetchall()

    def move(self, tid, next_status):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT status FROM ticket WHERE id=?', (tid,)).fetchone()
            if current is None:
                return 'Ticket not found.'
            old = current['status']
            if next_status not in TRANSITIONS[old]:
                return f'Cannot move #{tid} from {old} to {next_status}.'
            db.execute('UPDATE ticket SET status=? WHERE id=?', (next_status,tid))
            db.execute('INSERT INTO event(ticket,previous,status) VALUES(?,?,?)', (tid,old,next_status))
            return f'#{tid} moved: {old} → {next_status}.'

    def history(self, tid):
        with self.db() as db:
            return db.execute('SELECT previous,status,changed FROM event WHERE ticket=? ORDER BY id DESC LIMIT 15', (tid,)).fetchall()[::-1]


def ticket_id(value):
    if not value or not value.isascii() or not value.isdecimal() or len(value)>12 or int(value)<1:
        raise ValueError('Use a positive numeric ticket ID.')
    return int(value)


def build_application(token, desk, reporters, staff, *, request=None, updates_request=None):
    if not staff or any(type(uid) is not int or uid <= 0 for uid in staff | reporters):
        raise ValueError('Configure positive private Telegram user IDs and at least one staff ID.')
    builder = Application.builder().token(token)
    if request is not None:
        builder = builder.request(request)
    if updates_request is not None:
        builder = builder.get_updates_request(updates_request)
    app = builder.build()
    staff_commands = {'queue','move','history','export'}
    allowed = frozenset(staff | reporters)
    staff = frozenset(staff)

    async def handle(update, context):
        message = update.message
        if message is None or update.effective_user is None or message.chat.type != 'private':
            return
        actor = update.effective_user.id
        if actor not in allowed:
            return
        command = message.text.split()[0].split('@',1)[0][1:].lower()
        args = context.args
        operator = actor in staff
        try:
            if command in staff_commands and not operator:
                await message.reply_text('This command is available to staff only.'); return
            if command in {'start','help'}:
                answer = USAGE + (OPS if operator else '')
            elif command == 'new':
                if len(args)<3 or args[0].lower() not in CATEGORIES or args[1].lower() not in PRIORITIES:
                    raise ValueError('Use /new category priority description. See /help for options.')
                description = ' '.join(args[2:]).strip()
                if not 5 <= len(description) <= 500:
                    raise ValueError('Description must be 5 to 500 characters.')
                tid = desk.create(actor, args[0].lower(), args[1].lower(), description)
                answer = f'Opened #{tid} ({args[0].lower()} · {args[1].lower()}). Check it with /status {tid}.'
            elif command == 'mine':
                rows = desk.query(owner=actor)
                answer = 'Your tickets (latest 15)\n' + ('\n'.join(summary(row) for row in rows) or 'No tickets yet.')
            elif command == 'status':
                row = desk.get(ticket_id(args[0] if len(args)==1 else None), None if operator else actor)
                answer = 'Ticket not found.' if row is None else f'{summary(row)}\n{row["description"]}'
            elif command == 'queue':
                state = args[0].lower() if len(args)==1 else 'open'
                if len(args)>1 or state not in (*TRANSITIONS, 'open', 'all'):
                    raise ValueError('Use /queue [new|working|closed|all].')
                rows = desk.query(status=state)
                answer = f'Staff queue · {state} · first 15 by priority\n' + ('\n'.join(summary(row) for row in rows) or 'No matching tickets.')
            elif command == 'move':
                if len(args)!=2 or args[1].lower() not in TRANSITIONS:
                    raise ValueError('Use /move ID new|working|closed.')
                answer = desk.move(ticket_id(args[0]), args[1].lower())
            elif command == 'history':
                events = desk.history(ticket_id(args[0] if len(args)==1 else None))
                answer = 'Ticket not found.' if not events else 'Status history · latest 15 (UTC)\n' + '\n'.join(f'{e["changed"]} · {e["previous"] or "opened"} → {e["status"]}' for e in events)
            elif command == 'export':
                rows = desk.query(status='all',limit=1001)
                if len(rows)>1000:
                    raise ValueError('Export refused: more than 1,000 tickets. Use a local database workflow.')
                fields = ('id','category','priority','status','created')
                content = json.dumps([{key:r[key] for key in fields} for r in rows],ensure_ascii=False,indent=2).encode()
                await message.reply_document(document=io.BytesIO(content), filename='triage-summary.json', caption=f'{len(rows)} ticket summaries; no reporter IDs or descriptions.')
                return
            else:
                return
        except ValueError as error:
            answer = str(error)
        await message.reply_text(answer)

    app.add_handler(CommandHandler(['start','help','new','mine','status',*sorted(staff_commands)], handle))
    return app


def summary(ticket):
    return f'#{ticket["id"]} · {ticket["priority"]} · {ticket["category"]} · {ticket["status"]}'


def identifiers(env):
    raw = os.environ.get(env, '').strip()
    try:
        result = set(map(int,raw.split(','))) if raw else set()
        if any(i <= 0 for i in result):
            raise ValueError
        return result
    except ValueError as error:
        raise ValueError(f'{env} must contain comma-separated positive Telegram IDs.') from error


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db', required=True, help='Path in a private, access-controlled directory')
    p.add_argument('--poll', action='store_true', help='Explicitly start real Telegram polling')
    a = p.parse_args()
    token = os.environ.get('TELEGRAM_BOT_TOKEN')
    if not a.poll or not token:
        p.error('Live polling requires --poll, a local TELEGRAM_BOT_TOKEN, and a staff allowlist. For offline testing, see TRIAGE_DESK.md.')
    try:
        staff, reporters = identifiers('TRIAGE_STAFF_IDS'), identifiers('TRIAGE_REPORTER_IDS')
        if not staff:
            raise ValueError('TRIAGE_STAFF_IDS must not be empty.')
        app = build_application(token,Desk(a.db),reporters,staff)
    except ValueError as error:
        p.error(str(error))
    app.run_polling(allowed_updates=['message'])


if __name__ == '__main__':
    main()
